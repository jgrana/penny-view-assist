# Penny View Assist

The Grana family's copy of [View Assist](https://github.com/dinki/view_assist_integration)
by dinki and contributors, used for the Penny wall screen (see jgrana/penny-ai).

## Changes from upstream

- Marketplace name changed to "Penny View Assist" so it is easy to tell apart.
- No code changes yet. The integration domain stays `view_assist` so upstream updates merge
  cleanly and existing settings keep working.

## Installing in Home Assistant

Settings > Marketplace > Add from link > `jgrana/penny-view-assist` (needs the Marketplace
GitHub sign-in). Remove the upstream "View Assist" first, since both use the same domain.

## Pulling upstream updates

```
git remote add upstream https://github.com/dinki/view_assist_integration
git fetch upstream
git merge upstream/main
```

Then bump `version` in `custom_components/view_assist/manifest.json` (for example
`2026.7.0-penny.1`) and publish a GitHub release so the Marketplace offers the update.

## Sounds (2026.7.0-penny.10)

`custom_components/view_assist/penny/sounds/` is copied to `/media/penny/` at startup, so the files
show up in Media > My media and play on any speaker as `media-source://media_source/local/penny/<file>`.
`white_noise.mp3` is one hour of soft white noise (low-passed at 9 kHz, mono, 40 kbps), made with:
`ffmpeg -f lavfi -i "anoisesrc=color=white:amplitude=0.35:sample_rate=22050:duration=3600" -af "lowpass=f=9000,afade=t=in:d=3" -ac 1 -c:a libmp3lame -b:a 40k white_noise.mp3`.
Home Assistant restarts it when it ends (see penny-ai `ha/nursery_white_noise.yaml`).
