"""
Tasks are running code that is scheduled to run at a specific time or interval.
"""

import asyncio
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from discord.ext import commands, tasks
from deps.ai.ai_bot_functions import send_daily_ai_summary_guild
from deps.monthly_report import send_monthly_analytics_report_guild
from deps.streak_functions import announce_streak_milestones_for_guild
from deps.bot_common_actions import (
    check_voice_channel,
    delete_expired_match_start_gifs,
    finish_match_gifs_from_r6_tracker,
    persist_matches_and_refresh_rank_roles,
    persist_user_full_information_cross_guilds,
    post_queued_user_stats,
    reconcile_pending_tribemarkets,
    send_daily_question_to_a_guild,
)
from deps.mybot import MyBot
from deps.log import print_error_log, print_log
from deps.system_database import run_wal_checkpoint
from deps.tracker_block_alert import send_tracker_block_alert
from deps.functions_stats import send_daily_stats_to_a_guild
from deps.analytic_player_value_functions import compute_and_store_player_values
from deps.analytic_player_value_weekly import send_weekly_player_value_to_a_guild

# ZoneInfo and not pytz: a pytz timezone attached directly to time() uses the
# zone's LMT offset (-7:53 for Los Angeles), firing every task 53 minutes late.
pacific_tz = ZoneInfo("America/Los_Angeles")
time_send_daily_message = time(hour=7, minute=0, second=0, tzinfo=pacific_tz)
time_fetch_user_information = time(hour=1, minute=0, second=0, tzinfo=pacific_tz)
time_send_daily_stats = time(hour=11, minute=35, second=0, tzinfo=pacific_tz)
time_run_db_checkpoint = time(hour=3, minute=9, second=0, tzinfo=pacific_tz)
time_generate_ai_summary = time(hour=8, minute=45, second=0, tzinfo=pacific_tz)
time_check_streaks = time(hour=23, minute=50, second=0, tzinfo=pacific_tz)
time_monthly_analytics_report = time(hour=9, minute=30, second=0, tzinfo=pacific_tz)
time_compute_player_values = time(hour=2, minute=30, second=0, tzinfo=pacific_tz)
time_weekly_player_value = time(hour=10, minute=0, second=0, tzinfo=pacific_tz)
SATURDAY_WEEKDAY = 5


class MyTasksCog(commands.Cog):
    """Code that run a schedule"""

    def __init__(self, bot: MyBot):
        self.bot = bot
        self.bot.loop.create_task(self.start_task())  # Schedule the task to start when ready

    async def start_task(self):
        """Wait for the bot to be ready, then start the task"""
        await self.bot.wait_until_ready()  # Wait until the bot is ready
        # Task loops must not run before on_ready seeds the voice baseline: an
        # early GIF/LFG read of an empty cache replays pre-restart events.
        try:
            await asyncio.wait_for(self.bot.setup_completed.wait(), timeout=180)
        except asyncio.TimeoutError:
            print_error_log("MyTasksCog>start_task: setup_completed timed out; starting tasks anyway.")
        print_log("MyTasksCog>start_task: Bot is ready, starting tasks...")
        self.check_voice_channel_task.start()  # Start the task when the cog is loaded
        self.send_queue_user_stats.start()  # Start the task when the cog is loaded
        self.tracker_block_alert_task.start()  # Poke the owner when tracker.gg needs a human check
        self.reconcile_tribemarkets_task.start()  # Recover delayed markets after restart and during the day
        self.finish_match_gifs_task.start()  # Score match-start GIFs when nobody in the squad runs stats.cc
        self.delete_expired_match_start_gifs_task.start()  # Clean up GIFs after a restart interrupted delete_after
        self.send_daily_question_to_all_guild_task.start()  # Start the task when the cog is loaded
        self.daily_saving_active_user_match_stats_task.start()  # Start the task when the cog is loaded
        self.daily_saving_active_user_information_task.start()  # Start the task when the cog is loaded
        self.send_daily_stats_to_all_guild_task.start()  # Start the task when the cog is loaded
        self.run_db_checkpoint_task.start()  # Start the task when the cog is loaded
        self.send_daily_ai_summary.start()  # Start the task when the cog is loaded
        self.check_daily_streaks_task.start()  # Start the task when the cog is loaded
        self.send_monthly_analytics_report.start()  # Start the task when the cog is loaded
        self.daily_compute_player_values_task.start()  # Start the task when the cog is loaded
        self.send_weekly_player_value_task.start()  # Start the task when the cog is loaded
        print_log("MyTasksCog>start_task: Bot is ready, all tasks started")

    @tasks.loop(minutes=16)
    async def check_voice_channel_task(self):
        """
        Every x minutes capture who is in the voice channel and reflects the people in the schedule
        """
        try:
            await check_voice_channel(self.bot)
        except Exception as e:
            print_error_log(f"check_voice_channel_task task: {e}")

    @tasks.loop(minutes=3)
    async def send_queue_user_stats(self):
        """
        Every x minutes post to the gaming stats channel the queued user awaiting for their gaming session
        """
        try:
            await post_queued_user_stats()
        except Exception as e:
            print_error_log(f"send_queue_user_stats task: {e}")

    @tasks.loop(minutes=2)
    async def tracker_block_alert_task(self):
        """DM the owner from the bot's event loop; the block itself is detected in a browser thread."""
        await send_tracker_block_alert(self.bot)

    @tasks.loop(minutes=10)
    async def finish_match_gifs_task(self):
        """Put the final score on match-start GIFs from R6 Tracker when stats.cc did not report it."""
        try:
            await finish_match_gifs_from_r6_tracker()
        except Exception as e:
            print_error_log(f"finish_match_gifs_task task: {e}")

    @tasks.loop(minutes=15)
    async def delete_expired_match_start_gifs_task(self):
        """Enforce persisted GIF deletion deadlines that a restart interrupted."""
        try:
            await delete_expired_match_start_gifs()
        except Exception as e:
            print_error_log(f"delete_expired_match_start_gifs_task task: {e}")

    @tasks.loop(minutes=30)
    async def reconcile_tribemarkets_task(self):
        """Retry markets whose match result was not available from Stats.cc."""
        try:
            await reconcile_pending_tribemarkets()
        except Exception as e:
            print_error_log(f"reconcile_tribemarkets_task task: {e}")

    @tasks.loop(time=time_send_daily_message)
    async def send_daily_question_to_all_guild_task(self):
        """
        Send only once every day the question for each guild who has the bot
        """
        print_log(f"Sending daily schedule message, current time {datetime.now()}")
        for guild in self.bot.guilds:
            await send_daily_question_to_a_guild(self.bot, guild)

    @tasks.loop(hours=4)
    async def daily_saving_active_user_match_stats_task(self):
        """
        Every 4 hours, save matches and refresh rank roles for users active in the last 4 hours.
        Also includes users currently connected to voice channels.
        """
        print_log(f"Fetch recent stats and refresh rank roles, current time {datetime.now()}")
        await persist_matches_and_refresh_rank_roles(self.bot, hours=4)

    @tasks.loop(time=time_fetch_user_information)
    async def daily_saving_active_user_information_task(self):
        """
        Find the active users in the last 24 hours and save their user information in the database
        """
        print_log(f"Daily fetch user information and save in database, current time {datetime.now()}")
        now_utc = datetime.now(timezone.utc)
        # beginning_of_day = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
        # end_of_day = now_utc.replace(hour=23, minute=59, second=59, microsecond=999999)
        begin_time = now_utc - timedelta(days=1)
        end_time = now_utc
        await persist_user_full_information_cross_guilds(begin_time, end_time)

    @tasks.loop(time=time_send_daily_stats)
    async def send_daily_stats_to_all_guild_task(self):
        """
        Send only once every day the question for each guild who has the bot
        """
        print_log(f"Sending daily stats message, current time {datetime.now()}")
        for guild in self.bot.guilds:
            await send_daily_stats_to_a_guild(guild)

    @tasks.loop(time=time_run_db_checkpoint)
    async def run_db_checkpoint_task(self):
        """
        Every day, ensure the database is checkpointed
        """
        print_log(f"Running SQL Lite Checkpoint, current time {datetime.now()}")
        try:
            run_wal_checkpoint()
        except Exception as e:
            print_error_log(f"run_db_checkpoint_task task: {e}")

    @tasks.loop(time=time_generate_ai_summary)
    async def send_daily_ai_summary(self):
        """
        Every day, send an AI-generated summary.
        Stats are already collected by daily_saving_active_user_match_stats_task.
        """
        print_log(f"send_daily_ai_summary, current time {datetime.now()}")
        for guild in self.bot.guilds:
            await send_daily_ai_summary_guild(guild)

    @tasks.loop(time=time_check_streaks)
    async def check_daily_streaks_task(self):
        """
        Every day at 11:50 PM Pacific, check if any user's play streak just hit
        a milestone (3, 7, 14, 30 days) and announce it in the AI text channel.
        """
        print_log(f"check_daily_streaks_task, current time {datetime.now()}")
        for guild in self.bot.guilds:
            try:
                await announce_streak_milestones_for_guild(guild)
            except Exception as e:
                print_error_log(f"check_daily_streaks_task: Error for guild {guild.name}: {e}")

    @tasks.loop(time=time_monthly_analytics_report)
    async def send_monthly_analytics_report(self):
        """
        On the first day of each month, generate and send the previous month's analytics PDF report.
        """
        print_log(f"send_monthly_analytics_report, current time {datetime.now()}")
        for guild in self.bot.guilds:
            try:
                await send_monthly_analytics_report_guild(guild)
            except Exception as e:
                print_error_log(f"send_monthly_analytics_report: Error for guild {guild.name}: {e}")

    @tasks.loop(time=time_compute_player_values)
    async def daily_compute_player_values_task(self):
        """
        Every night, recompute the team-balancing player values for every user.
        All users and not only the recently active ones: the values decay with
        calendar time, so idle players must keep dropping until they play again.
        """
        print_log(f"daily_compute_player_values_task, current time {datetime.now()}")
        try:
            await asyncio.to_thread(compute_and_store_player_values)
        except Exception as e:
            print_error_log(f"daily_compute_player_values_task task: {e}")

    @tasks.loop(time=time_weekly_player_value)
    async def send_weekly_player_value_task(self):
        """
        Every Saturday at 10am Pacific, post the player value leaderboard image
        (top 60 users active in the last 30 days) in the AI channel.
        """
        now = datetime.now(pacific_tz)
        if now.weekday() != SATURDAY_WEEKDAY:
            return
        print_log(f"send_weekly_player_value_task, current time {now}")
        for guild in self.bot.guilds:
            try:
                await send_weekly_player_value_to_a_guild(guild, datetime.now(timezone.utc))
            except Exception as e:
                print_error_log(f"send_weekly_player_value_task: Error for guild {guild.name}: {e}")

    ### ============================ BEFORE LOOP ============================ ###

    @check_voice_channel_task.before_loop
    async def before_check_voice_channel_task(self):
        """Wait for the Voice Channel Task to have the bot ready"""
        print_log("MyTasksCog>check_voice_channel: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @send_queue_user_stats.before_loop
    async def before_send_queue_user_stats(self):
        """Wait for the Send Daily Message Task to have the bot ready"""
        print_log("MyTasksCog>send_queue_user_stats: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @send_daily_question_to_all_guild_task.before_loop
    async def before_send_daily_question_to_all_guild_task(self):
        """Wait for the Send Daily Message Task to have the bot ready"""
        print_log("MyTasksCog>send_daily_question_to_all_guild_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @daily_saving_active_user_match_stats_task.before_loop
    async def before_daily_saving_active_user_match_stats_task(self):
        """Wait for the download matches task for the bot ready"""
        print_log("MyTasksCog>daily_saving_active_user_match_stats_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @daily_saving_active_user_information_task.before_loop
    async def before_daily_saving_active_user_information_task(self):
        """Wait for the download user information task for the bot ready"""
        print_log("MyTasksCog>daily_saving_active_user_match_stats_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @send_daily_stats_to_all_guild_task.before_loop
    async def before_send_daily_stats_to_all_guild_task(self):
        """Wait for the daily stats task for the bot ready"""
        print_log("MyTasksCog>send_daily_stats_to_all_guild_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @run_db_checkpoint_task.before_loop
    async def before_run_db_checkpoint_task(self):
        """Wait for the checkpoint task for the bot ready"""
        print_log("MyTasksCog>run_db_checkpoint_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @send_daily_ai_summary.before_loop
    async def before_send_daily_ai_summary(self):
        """Wait for the AI summary task for the bot ready"""
        print_log("MyTasksCog>send_daily_ai_summary: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @check_daily_streaks_task.before_loop
    async def before_check_daily_streaks_task(self):
        """Wait for the streak check task for the bot ready"""
        print_log("MyTasksCog>check_daily_streaks_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @send_monthly_analytics_report.before_loop
    async def before_send_monthly_analytics_report(self):
        """Wait for the monthly analytics report task for the bot ready"""
        print_log("MyTasksCog>send_monthly_analytics_report: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @daily_compute_player_values_task.before_loop
    async def before_daily_compute_player_values_task(self):
        """Wait for the player value computation task for the bot ready"""
        print_log("MyTasksCog>daily_compute_player_values_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    @send_weekly_player_value_task.before_loop
    async def before_send_weekly_player_value_task(self):
        """Wait for the weekly player value task for the bot ready"""
        print_log("MyTasksCog>send_weekly_player_value_task: Waiting for bot to be ready...")
        await self.bot.wait_until_ready()

    ### ============================ UNLOAD COG ============================ ###
    async def cog_unload(self):
        self.check_voice_channel_task.cancel()
        self.send_queue_user_stats.cancel()
        self.send_daily_question_to_all_guild_task.cancel()
        self.daily_saving_active_user_match_stats_task.cancel()
        self.daily_saving_active_user_information_task.cancel()
        self.send_daily_stats_to_all_guild_task.cancel()
        self.run_db_checkpoint_task.cancel()
        self.send_daily_ai_summary.cancel()
        self.check_daily_streaks_task.cancel()
        self.send_monthly_analytics_report.cancel()
        self.daily_compute_player_values_task.cancel()
        self.send_weekly_player_value_task.cancel()
        self.finish_match_gifs_task.cancel()


async def setup(bot):
    """Setup function to add this cog to the bot"""
    await bot.add_cog(MyTasksCog(bot))
