[![codecov](https://codecov.io/gh/MrDesjardins/python-discord-scheduler-bot/graph/badge.svg?token=k56oCsm7fW)](https://codecov.io/gh/MrDesjardins/python-discord-scheduler-bot)

# Discord Bot

The project is a Python Discord bot that aim to perform repetitive tasks for a gaming community around Ubisoft Rainbow Six Siege.

# What is this Bot doing?

1. The bot sends a daily message to a specific channel of the guild asking the user when they plan to play the game. It uses reaction by emoji for user to specify many range of hours that they plan to play.
2. The bot allows a user to specify a recurrent schedule.
3. The bot sends a voice message to the first user that joins the voice channel giving who is about to come play (optional).
4. The bot has administrative features with many statistics and analytics giving hindsight on the user's activity to pro-actively reaching folks.
5. The bot allows users to know everyone's timezone in a specific voice channel to help identifying the best host.
6. The bot has a tournament system allowing moderator to create a single elimination tournament with lost reporting and bracket visualization.
7. The bot allows user to place fake bets on each match of a tournament.
8. The bot has a daily stats posted to a configured channel.
9. The bot uses the Discord activity API to determine when a user in a stack is back in the menu, ready to play and send a LFG (looking for group) message if the user is not in a full stack automatically.
10. The bot has AI generated summary of what happened in the last 24 hours in term of matches played, kills, deaths, etc. The summary is sent to a specific channel of the guild.
11. Tournament support 1v1 but also team tournament. The bot can handle 1v1, 2v2, 3v3, 4v4 and 5v5 tournaments.
12. User can communicate by at-mentioning the bot or replying to the bot's message. The bot will generate an answer based on the context of the conversation and the user's question. The bot can also answer questions about the game, statistics, and other information related to the game. This feature is powered by the Gemini and Open AI API and uses the database to fetch statistics and information about the game.
13. Allows user to follow any user and get notified when one of their followed users joins a voice channel.
14. Has a custom game mode (10-man) that proposes maps by using stats to find the worst maps of the 10-man participants and organizes teams using stats (KD, % win, etc).
15. The bot tracks consecutive daily play streaks per user and allows anyone to check their current streak or another user's streak.
16. Users with 350+ hours of activity can create a private voice channel under a configured category. Only the creator can join and drag others in; the channel is automatically deleted when empty. Multiple private channels can exist simultaneously.

# What does the Bot look like?

## Daily Message

The bot sends a daily message to the guild asking the user when they plan to play the game. The user can react to the message with the hours they plan to play. By default, the bot fills the timeline with folks who used the `/addschedule` which allows user to set week day and time in advance. The bot automatically adjust the schedule every 15 minutes by looking at the voice channel and add people in the schedule.

![Daily Message](readme_assets/daily_message.png)

# Gaming Session

Everytime someone leave a voice channels that is configured as part of the gaming voice channel, the bot collects the `active` user account and fetches the statistic.

![Gaming Session](readme_assets/bot_gaming_session_example.png)

# Tournament

The bot allows the moderator to create a single elimination tournament. The tournament is created by the moderator and the user can report the lost. The bot will generate a bracket and the user can see the progress of the tournament.

![Tournament](readme_assets/TournamentReportingLost.gif)

## Standalone Tourney Signups

In the server with the Tourney role (`1579259660849119242`), administrators can run:

- `/tourney publish channel:<channel> [details:<announcement text>]` to post signup buttons in a text or announcement channel. Only one post can be open at a time. If it is deleted, run `publish` again to replace it.
- `/tourney roster` to privately see the current Tourney role holders and headcount. A long roster is attached as a text file.
- `/tourney close` to stop joins and withdrawals on the post. Existing role holders keep their roles, and the roster remains available. A new post uses the same role, so existing holders are still signed up.

The bot needs **Manage Roles**, with its highest role above the Tourney role, and **View Channel**, **Send Messages**, **Embed Links**, and **Read Message History** in the signup channel. Players can use **Join Tourney** and **Withdraw** to add and remove the role. Set channel permissions for the Tourney role in Discord as those channels open. These signups are separate from automated brackets and betting.

# Bets

For every tournament, user can bet on matches. The user can see the leaderboard of the bets and the active bets. The system determines the odds depending of some statistics and adjust dynamically the bet as people vote.

![Bet Active](readme_assets/bet_active_bets.png)

Every time a match is completed, the money is distributed to the winners.

![Bet Wins Distributed](readme_assets/bet_distributed.png)

# Daily Stats

The bot show stats about the last 7 days every day like the number of T/K, numbers of kills divided by matches, the most used operators by users, etc.

![Example of a daily stats](readme_assets/daily_stats_example1.png)

# Auto-LFG

The auto-lfg feature is a feature that allows the bot to send a message to the guild when a user is back in the menu (from a arcade, AI, etc or when a stack complete a rank match).

![Example of an LFG sent by the bot](readme_assets/auto_lfg.png)

## Admin Console

The admin console allows recurrent task in development (local) or in production (Linux Machine). The admin can execute tests or run visualizations of the user activity.
![Admin Menu](readme_assets/botadmin.gif)

## Visualization of User Relationship

One of the administrative feature is to see the relationship between users. The bot uses the voice channel to see who is playing with whom and generate a network graph.

![2D Relationship](readme_assets/2d_relationship_graph.png)

The visualization is also in 3D.

![3D Relationship](readme_assets/3d_relationship.gif)

## Visualization of the Inactive User

The bot keeps track of who is joining the voice channels. The bot can generate a visualization of the inactive user.

![Inactive](readme_assets/inactive_users.png)

## Visualization of the Duo

The bot can analyze who is playing with whom at the same time (in the same voice channel) and create a graph of the most common duo.

![Duo](readme_assets/duo.png)

## Visualization of the Total Voice Time

The bot can gives you who is the most active in the voice channels.

![Voice Active](readme_assets/total_voice.png)

## Visualization of which Week Day is the Most Active per User

The bot can generate a matrix of the most active day of the week for each user.

![Weekday Activity](readme_assets/week_day_activity.png)

# Bot AI Conversation

The bot can answer questions about the game, statistics, and other information related to the game. The bot uses the Gemini AI API to generate answers based on the context of the conversation and the user's question.

![AI Conversation](readme_assets/ai_communication1.png)

# Bot Commands

## User Commands

### Profile Commands

#### setupprofile

A new user must run `/setupprofile` to set up their profile. The command prompts for their Ubisoft account name, fetches their maximum rank from R6 Tracker, and assigns the corresponding role. Without this step the user will have limited access to the server.

### Game Commands

#### lfg

A user in a voice channel can use the `/lfg` command to notify the other users. The command will calculate the amount of user required and post who is already in the voice channel with a `@here` mention.

### Schedule Commands

#### addschedule

User can react to a message every day or can use the `/addschedule` command to set a schedule. The command allows selecting day of the weeks and many hours. If the user executes the command multiple times, the previous schedule will be overridden.

#### removeschedule

Once a user set a schedule, they can remove it using the `/removeschedule` command or calling the `/addschedule` which will override the previous schedule.

#### seeschedule

`/seeschedule` command will show the current schedule of the user.

### Timezone Commands

#### setmytimezone

Allows a user to specify which timezone they are in.

#### getusertimezone

Allows a user to retrieve a user timezone

#### gettimezones

Allows a user to get the list of timezones of all people in a specific voice channel.

### Rank/Role Commands

#### setmymaxrankaccount

Allows the user to set their Ubisoft account name used for fetching the maximum rank they achieved and assigning the corresponding role.

#### setmyactiveaccount

Allows the user to set the Ubisoft account name used for real-time stats collection after gaming sessions. This can be different from the max-rank account.

### Tournament Commands

#### registertournament

Every user interested to participate in the tournament must register using the `/registertournament` command.

#### reportlosttournament

Allows to report a lost. If there are many tournaments, the user needs to specify the tournament name from a list. Otherwise, only the score is required.

![Tournament](readme_assets/TournamentReportLost.png)

#### seebrackettournament

Allows to see the current bracket. The bracket is automatically updated to the tournament text channel on a report of a lost. The command allows to regenerate it.

![Tournament](readme_assets/TournamentSeeBracketCommand.png)

### Streak Commands

#### mystreak

`/mystreak` shows the current consecutive daily play streak for you or another user. A streak increments each day you appear in a tracked voice channel and resets if you miss a day.

```
/mystreak               → your own streak
/mystreak user:@Alice   → Alice's streak
```

### Private Voice Channel Commands

#### privatechannel

`/privatechannel` creates a private voice channel under the category configured by an administrator. Requirements and behaviour:

- Requires **350 hours** of tracked voice activity on the server.
- Only the creator can connect by default; everyone else can see the channel but cannot join on their own.
- The creator can click to join/rejoin their own private channel.
- The creator uses `/privatechannelinvite @user` to grant a member access and send them a DM with a join link.
- The channel is **automatically deleted** when it becomes empty.
- Multiple private channels can exist at the same time across different users.
- An optional `track` parameter (default `true`) controls whether time spent in the channel counts toward activity stats. Set `track:False` to create an off-the-record session.

```
/privatechannel                → tracked private channel
/privatechannel track:False    → untracked private channel
```

#### privatechannelinvite

Once you have a private channel, use `/privatechannelinvite @user` to grant a member access and DM them a direct join link. Only the creator of the active private channel can use this command.

```
/privatechannelinvite user:@Alice   → grants Alice access and DMs a join link
```

### Following Commands

#### followuser

Add a member of the guild to follow.

#### unfollowuser

Remove a followed member

### seefollower

See the list of members you follow

### Custom Game (10-man)

#### subscribecustomgame

Add to the list that will get ping if a custom game is looking for people

#### unsubscribecustomgame

Remove yourself of the list. You won't be ping in the future if a custom game stats

#### seecustomgamesubscriptions

See the list of people subscribed to custom game

#### customgamelfg

Send a ping to all subscribed people who are in the `/subscribecustomgame` group

#### customgamemaketeam

Once you have your full amount of people (10-man) you can start the process to select the map and creating the two teams

## Moderators/Administrator Commands

### Schedule Commands

#### modadduserschedule

An administrator can add a schedule (hours) for a user for the current day.

#### modrefreshschedule

If the bot is down, call the function to refresh the cache from the reaction of the message.

#### modforcesendschedule

Force sending the daily question regardless if it was already sent or not (in the cache). Useful if the cache has the value that the message was sent but it crashed and the message was never sent.

#### modapplyschedule

Force the bot to check the cache for user's schedule and apply it on the current day.

### Timezone commands

#### modsetusertimezone

Allows an administrator to set the timezone of a user.

### Channels Commands

### modtextschedulechannel

The bot needs to send daily messages to a specific channel of the guild. The action specifies which channel the bot will send a daily message. Without this configuration, the bot will skip the guild daily message.

#### modseeschedulechannel

Allows to see what is the text channel configured for the guild to send the schedule every day.

#### modvoicechannel

The bot needs to know which voice channel to check for the guild. The action specify which channel the bot check activity. Without this configuration, the bot will skip the voice participation. Calling the function many times adds up the voice channels.

#### modseevoicechannels

Allows to see what is the voice channels configured for the guild.

#### modresetvoicechannel

Remove all voice channels configuration. It is good to reset and add the voice channels again.

#### modsetprivatechannelcategory

Set the Discord category under which private voice channels will be created when users run `/privatechannel`. Only one category can be configured per guild.

#### modseeprivatechannelcategory

Display the category currently configured for private voice channels.

### Tournament Commands

#### modcreatetournament

The moderator can create many tournaments. The tournament is a single elimination tournament. The tournament is created with a name, the number of players, and a `first_to` value indicating how many rounds a player must win to win each game. The tournament is created with the current date and time.

![Tournament](readme_assets/Tournament_Creation.png)

#### modstarttournament

Start a tournament that has been created and has enough registered participants. This locks registration and generates the initial bracket.

#### modreportlosttournament

In case a user does not report a loss, a moderator can unblock the tournament by reporting the loss on the behalf of the user.

#### modshowendtournamentresult

Display the final results and standings once a tournament has concluded.

#### modtexttournamentchannel

Set the text channel to send the bracket and messages about the tournament

#### modseestournamentchannel

Allows to see what is the text channel configured for the guild to send the tournament information.

### Betting Commands

#### betleaderboard

User can see who won the most for a specific tournament in term of bets.

#### betactivetournament

User can see the active (not closed) bet for a specific tournament that every user placed.

#### bet

User can place a bet on a specific user for a specific tournament.

#### betwallet

User can see how much money they have in their wallet.

### Bot Behaviors

#### modenablebotvoice

Turn on and off the feature that the bot goes into the voice channel to send a voice mesage to the first user.

### Analytics

#### modshowcommunity

Generate an image that is a network graph of the users and with whom they play the most.

#### modplot

Admin-only. Render any of the predefined `botadmin.py` visualizations directly in Discord and receive the PNG as an ephemeral reply. Pick `graph` and a `period` preset; `from_day_ago`/`to_day_ago` override the preset for a custom window. Graphs that need a person take `user`, and `modplot`'s outside-partner graph also takes `top`.

#### modstatsmatches

Display match statistics for a user over a configurable time window.

#### modstatsactiveusers

Show which users have been most active (by voice time) over a recent period.

#### moduserinformationsactiveusers

Display detailed profile information for the most active users.

#### moddailystats

Force-send the daily stats summary to the configured channel immediately, without waiting for the scheduled task.

#### modgenaisummary

Force-generate and post an AI-written summary of the last 24 hours of match activity to the configured AI channel.

#### modvoicecurrentactivity

Display the current Siege activity state (menu, ranked, custom game, etc.) for all users currently in voice channels.

#### modbotpermission

Display the bot's effective permissions in the current channel. Useful for diagnosing permission issues.

#### modversion

Give the latest SHA of the commit. Helps to ensure that the bot is running the latest version.

## Owner Commands

### modresetcache

Reset the cache for the administration guild.

# Discord Administration

## Discord Configuration

### Set Up a Discord Bot Account

Create a Discord Application:

1. https://discord.com/developers/applications
1. Click on "New Application" and give it a name.
1. Currently, this application has two applications: `GameTimeScheduler` and `GameTimeScheduler_Dev`. The first one is for production and the second one is for development.

### Create a Bot:

In your application, navigate to the "Bot" tab.

1. Click "Add Bot" and confirm.
1. Under "TOKEN", click "Copy" to get your bot's token. Keep this token secure!

### Invite the Bot to Your Server:

Navigate to the `OAuth2` tab and then `URL Generator`.
Under `Scopes` select:

1. `bot`
1. `applications.commands`

Under "Bot Permissions", select the necessary permissions:

1. View Audit Log
1. Manage Roles
1. Manage Channels
1. Kick Members
1. Ban Members
1. Change Nickname
1. Manage Nickname
1. View Channels
1. Send Messages
1. Manage Messages
1. Read Message History
1. Mention Everyone
1. Add Reactions
1. Connect
1. Move Members
1. Set Voice Channel Status

Copy the generated URL and open it in your browser to invite the bot to your desired server.

```sh
# Production Bot
https://discord.com/oauth2/authorize?client_id=1279592054996996219&permissions=281475464506582&redirect_uri=https%3A%2F%2Fdiscord.com%2Foauth2%2Fauthorize&integration_type=0&scope=bot+applications.commands

# Dev Bot
https://discord.com/oauth2/authorize?client_id=1282412272458924103&permissions=281475464506582&redirect_uri=https%3A%2F%2Fdiscord.com%2Foauth2%2Fauthorize&integration_type=0&scope=bot+applications.commands
```

You also need the `Presence Intent` to be checked (located above the bot permission, same page). This will allows the bot to see who is playing the game and what is the status of the user (menu, playing, etc).

# Create a TRN Developer Account

To get the statistics of the user, you need to create a developer account on the TRN website. The TRN API is used to get the statistics of the user. The API key is required to get the statistics of the user.

1. Create an account on the TRN website: https://tracker.gg/developers
2. E.g. https://tracker.gg/developers/apps/330f2e3d-c58f-4170-a4c1-65710ba2e55d

# Local Development Configuration

## .Env file

The .env file should contain the following in development. These values should be kept secret and be
environment variable for your private deployment.

```
ENV=dev # or prod
BOT_TOKEN=<bot token>
BOT_TOKEN_DEV=<bot token>
GEMINI_API_KEY=<gemini api token>
OPENAI_API_KEY=<open ai api token>
```

## Running the bot in Dev:

To run the bot in development, you can use the following commands.

```sh
source .venv/bin/activate
python3 bot.py # or ./bot.py
```


# Installation on a Ubuntu

1. Upgrade apt packages `sudo apt-get update` and upgrade `sudo apt-get upgrade`
2. SSH into the machine
3. `ssh pdesjardins@10.0.0.181`
4. Clone the repository
5. `git clone https://github.com/MrDesjardins/python-discord-scheduler-bot.git`
6. Install `uv`: `curl -LsSf https://astral.sh/uv/install.sh | sh` 
7. Edit the environment variables file `/etc/environment` (require sudo)

```sh
ENV=prod
BOT_TOKEN=<bot token>
TRN_API_KEY<TRN token>
GEMINI_API_KEY=<api key>
OPENAI_API_KEY=<api key>

# Required for solving a tracker.gg challenge by hand: keeps the clearance in a Chrome profile
# shared by the bot and the maintenance command below. Without it the bot uses a temporary profile.
BROWSER_PROFILE_DIR=/home/<service-user>/.cache/gametimescheduler/chrome-profile
# Development only, when watching the bot's browser: extra seconds to finish a challenge by hand.
# Leave unset in production: nobody sees the Xvfb window and each challenged user would hold the
# browser lock for that long.
# BROWSER_CLOUDFLARE_MANUAL_WAIT=300
```

The tracker request uses three fallbacks in order: (1) reuse the persistent browser clearance
cookie; (2) run the automatic Cloudflare solver, clicking the Turnstile widget or press-and-hold and retrying with fresh cookies
when a stale clearance loops; (3) offer the optional visible-browser window and then DM the owner
for a human solve. `/modtrackerstatus` (administrator) runs a live probe instead of waiting for a
DM.

When tracker.gg blocks the bot, or every automatic attempt fails, the owner of the Discord
application gets a DM (at most one per hour) with the command to run from a computer with X11
forwarding enabled (on Windows, from WSL: PowerShell has no X server). The bot can keep running: the command holds the browser lock, so the
bot stays out of the profile until it finishes.

```sh
ssh -Y <service-user>@<production-host> \
  'cd /path/to/python-discord-scheduler-bot && ENV=dev .venv/bin/python deployment/validate_tracker_cloudflare.py'
```

Tick the box in the Chrome window and press Enter. The command sends one tracker.gg request to
check the result. If it worked, press **Solved, retry now** in the DM to end the cooldown.

11. Install ffmpeg for the audio

```sh
sudo apt-get install ffmpeg
```

12. Install SqlLite3 for analytic

```sh
sudo apt install sqlite3
```

13. Install OpenBLAS for numpy used in the generation of relation analytic between user. This might require other dependencies and must have the latest APT packages.

```sh
sudo apt-get install libopenblas-base
sudo apt-get install libjpeg-dev zlib1g-dev libtiff-dev libopenjp2-7-dev
```

14. Install the systemd that will run the bot at startup

```sh
sudo cp systemd/gametimescheduler.service /etc/systemd/system/gametimescheduler.service
sudo systemctl daemon-reload
sudo systemctl enable gametimescheduler.service
sudo systemctl stop gametimescheduler.service
sudo systemctl start gametimescheduler.service

sudo journalctl -u gametimescheduler.service -n 1000 -f
```

15. Install Chrome for the web scraping

```sh
wget -q -O - https://dl.google.com/linux/linux_signing_key.pub | sudo gpg --dearmor -o /usr/share/keyrings/google.gpg
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google.gpg] http://dl.google.com/linux/chrome/deb/ stable main" \
  | sudo tee /etc/apt/sources.list.d/google-chrome.list

sudo apt update
sudo apt install -y google-chrome-stable xvfb
```

## TribeMarkets match voting integration

The ranked-match start flow can optionally create a binary prediction market in
the `Circus Maximus` Tribe. The bot posts interactive **Predict Yes** and
**Predict No** buttons directly under the existing **Match Starting** GIF. A
button click creates a private, short-lived TribeMarkets confirmation link;
the user reviews the outcome and default stake before confirming. The button
itself never spends credits. The market description includes the Discord
display names, match date, map (when stats.cc has reported it), and the Yes/No
win prediction.

Configure the integration with environment variables (keep the API key secret):

```sh
TRIBEMARKETS_API_URL=https://tribemarkets.com/v1
TRIBEMARKETS_API_KEY=your-tribe-bound-api-key
TRIBEMARKETS_TRIBE_SLUG=circus-maximus
# Optional: use the UUID to avoid resolving the slug on every match.
# TRIBEMARKETS_TRIBE_ID=your-circus-maximus-tribe-id
TRIBEMARKETS_CLOSE_SCORE=2
TRIBEMARKETS_SHARE_LINK_HOURS=168
TRIBEMARKETS_DEFAULT_STAKE=10
# Community-backed match markets are the default; use parimutuel for member-only pools.
TRIBEMARKETS_SETTLEMENT_RULE=sponsored_parimutuel
TRIBEMARKETS_SPONSOR_LIQUIDITY=100
TRIBEMARKETS_VALIDATION_MODE=manual
```

The API key must be bound to the Circus Maximus Tribe and have permission to
create/close/edit markets and submit resolutions. With `manual` validation, the
bot submits the authoritative stats.cc win/loss result to TribeMarkets after
the match; the platform's normal challenge window then finalizes settlement.
The bot closes voting as soon as either score reaches 2 (for example, 2-0 or
1-2), but it does not resolve from that score alone because Rainbow Six can
expose intermediate round scores.

Stats.cc is preferred, but it is not required. If no squad member publishes
stats.cc telemetry, the market remains explicitly pending and the bot later
matches the squad's delayed R6 Tracker histories by ranked match UUID and start
time. It then updates the market title with the map and resolves using
`resolution_source: r6_tracker`. Pending markets are stored in the bot's local
SQLite database and retried after users leave voice, every 30 minutes, and at
startup, so a Discord presence gap or bot restart does not lose the market.

Once the result is settled, the bot reads TribeMarkets' result summary and
edits the voting message with the winning prediction, pool total, correct and
incorrect prediction counts, highest earner, biggest loss, and a compact
per-prediction breakdown for small matches. The message always keeps a direct
link to the specific market. If signed validation is enabled and the challenge
window is still open, the message remains in a pending state until a later
result-summary read can confirm settlement.

For stronger provider authentication, configure a Tribe-bound key with
validation submission permission and use:

```sh
TRIBEMARKETS_VALIDATION_MODE=signed_bot_with_challenge
TRIBEMARKETS_VALIDATION_PROVIDER_ID=discord-scheduler-bot
TRIBEMARKETS_VALIDATION_CHALLENGE_MINUTES=15
```

If `TRIBEMARKETS_API_KEY` is not configured, the bot keeps its existing GIF-only
behavior. A failure to create or update a market does not prevent the match GIF
from being posted.

## Python Environment and Dependencies

Here are few commands to set up the environment and dependencies.

### Only do this in the Raspberry PI:
```sh
sudo nano ~/.config/pip/pip.conf
```
Set the current index which focus on Raspberry PI supported packages with fallback to generic:
```
[global]
index-url = https://www.piwheels.org/simple
extra-index-url = https://pypi.org/simple
```
Then install Python by building:

```sh
sudo apt update
sudo apt install -y \
  build-essential \
  libffi-dev \
  libbz2-dev \
  liblzma-dev \
  libsqlite3-dev \
  libssl-dev \
  zlib1g-dev \
  libncurses5-dev \
  libgdbm-dev \
  libreadline-dev \
  tk-dev \
  uuid-dev

cd /usr/src
sudo wget https://www.python.org/ftp/python/3.10.14/Python-3.10.14.tgz
sudo tar xzf Python-3.10.14.tgz

cd /usr/src/Python-3.10.14
sudo make clean

CPPFLAGS="-I/usr/include/arm-linux-gnueabihf" \
LDFLAGS="-L/usr/lib/arm-linux-gnueabihf" \
./configure --enable-optimizations

make -j4
sudo make altinstall
```

### Everywhere:

```sh
# Install system dependencies
sudo apt update
sudo apt install -y \
  build-essential \
  libffi-dev \
  libbz2-dev \
  liblzma-dev \
  libsqlite3-dev \
  libssl-dev \
  zlib1g-dev \
  libncurses5-dev \
  libgdbm-dev \
  libreadline-dev \
  tk-dev \
  uuid-dev

PIP_INDEX_URL=https://pypi.org/simple pip install cffi

```

## SQLite3

Add in your `~/.zshrc` or `~/.bashrc` the following line to have the SQLite3 headers and columns configuration from the root .sqliterc file.

```sh
alias sqlite3="sqlite3 --init .sqliterc"
```

## Debugging

If the service does not start, you can check the status of the service with the following command:

```sh
sudo systemctl status gametimescheduler.service
```

You can check the log in the service journal:

```sh
sudo journalctl -u gametimescheduler.service --reverse
```

Real-time check:

```sh
sudo journalctl -u gametimescheduler.service -n 1000 -f
```

Checking the log file (last 200 or real-time):

```sh
tail -n 200 app.log
tail -n 200 app.log -f
```

## Linting

To lint the code, you can use the following command:

```sh
pylint **/*.py
black **/*.py
mypy deps
mypy cogs
mypy tests
```

# Deployment

The best way to code and publish a new version is to code, push in GitHub, and then pull the code in the Raspberry Pi. The script `deployment/update.sh` does the fetching, install the dependencies and restart the service.

```sh
deployment/update.sh
```

# Analytic Data

The bot listen to the voice channels selected by the administrator and store the data in a database. The analytic concerns the user, the channel, the time in/out. The goal is establishing pattern which may help in the future scheduling and also see if how we may predict the user's activity and suggest partners.

Information are in the `user_activity.db` database. You can access the database using the following command which download the database in the current directory and open it.

```sh
analytics/transfer.sh
sqlite3 user_activity.db
```

You can also while developing using the test script with `python3 test_analytics_fake_date.py` which will use the local database and generate fake data. You can see the data but also the generated images.

# Unit Tests

```sh
pytest -v -s ./tests/*_unit_test.py
```

# Integration Tests

```sh
pytest -v -s ./tests/*_integration_test.py
```

# Coverage Tests on Unit Tests

```sh
coverage run --omit="./tests/*" -m pytest -v -s ./tests/*unit_test.py && coverage html
```

# Space Issue

Logs can accumulate and make the server run out of space. You can remove the logs by running the following command:

Check the size of large files:

```sh
sudo find / -type f -size +50M -exec ls -lh {} \; | awk '{ print $9 ": " $5 }'
```

See what is the issue with logs:

```sh
sudo du -h --max-depth=1 /var/log | sort -rh
```

To see the journal size:

```sh
sudo journalctl --disk-usage
```

Reduce the journal logs, kill the logs for syslog and deamon log:

```sh
sudo truncate -s 0 /var/log/daemon.log
sudo truncate -s 0 /var/log/syslog
sudo journalctl --vacuum-size=100M
sudo journalctl --vacuum-time=7d
```

Configure journal and syslog retention:

```sh
sudo journalctl --vacuum-size=100M
sudo nano /etc/logrotate.d/rsyslog
sudo systemctl restart rsyslog
sudo nano /etc/systemd/journald.conf
SystemMaxUse=100M
```
# Todos

1. 

### Profile setup via stats.cc

`/setupprofile` resolves PC Ubisoft account names and current/peak ranks through
stats.cc rather than the R6 Tracker browser. No API key is needed for the
anonymous profile lookup verified on 2026-11-10. `STATS_CC_API_KEY` is optional:
if you obtain one, the bot sends it automatically. The published API documents
require credentials, so anonymous availability may change; see
https://api.stats.cc/siege/docs. Profile lookup failures return a private message
and leave the saved profile unchanged. Unknown names may need a retry after
stats.cc finishes looking them up with Ubisoft.
