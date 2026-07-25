# launchd templates

Six scheduled jobs for macOS. Every path in these files is the placeholder
`__BRAIN_HOME__` — replace it with your Brain directory (`~/brain` by default,
or whatever you set as `BRAIN_HOME`).

## Install all of them

```bash
for f in launchd/*.plist; do
  name=$(basename "$f")
  sed "s|__BRAIN_HOME__|$HOME/brain|g" "$f" > "$HOME/Library/LaunchAgents/$name"
  launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/$name"
done
```

## Install one

```bash
sed "s|__BRAIN_HOME__|$HOME/brain|g" launchd/com.brain.daily.plist \
  > ~/Library/LaunchAgents/com.brain.daily.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.brain.daily.plist
```

## Jobs

| File | When | Command |
| --- | --- | --- |
| `com.brain.daily.plist` | daily 06:30 | `brain daily` — subscriptions, sources, digest |
| `com.brain.discover.plist` | daily 12:00 | `brain discover` — scout by topics |
| `com.brain.reflect.plist` | Sun 07:00 | `brain reflect` — weekly reflection |
| `com.brain.dream.plist` | Sun 07:30 | `brain dream` — proposed profile updates |
| `com.brain.post.plist` | Fri 07:00 | `brain post --weekly` — post draft |
| `com.brain.telegram.plist` | always | `brain telegram listen` — the bot (KeepAlive) |

Times are local. Change them by editing `StartCalendarInterval` before installing
(`Weekday` is 0 = Sunday). Each job logs to `__BRAIN_HOME__/.logs/<name>.log`.

## Manage

```bash
launchctl bootout gui/$(id -u)/com.brain.daily                     # disable
launchctl kickstart -k gui/$(id -u)/com.brain.telegram             # restart (after code changes)
launchctl print gui/$(id -u)/com.brain.daily | head -20            # status
```
