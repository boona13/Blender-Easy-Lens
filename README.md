# Blender Easy Lens

Build an interactive Snapchat Lens from Blender. Edit a model beside a live portrait, wire a tap or a smile to an action, then build a private test Lens with Snap’s Easy Lens CLI.

**[Download Blender Easy Lens 0.9.2](https://github.com/boona13/Blender-Easy-Lens/releases/download/v0.9.2/BlenderEasyLens-0.9.2.zip)** · [Setup and examples](docs/guide.md) · [What exports](docs/compatibility.md) · [Report an issue](https://github.com/boona13/Blender-Easy-Lens/issues)

![Star Circuit in Blender with a real performer, editable glasses, visual logic and a score of one](docs/star-circuit-live.png)

*Star Circuit running on a recorded performance in Blender. Use Track MP4 to try your own footage.*

## Try it in two minutes

1. Use **Blender 5.1**. Download **BlenderEasyLens-0.9.2.zip** above and keep it zipped. The GitHub source archive is for development.
2. In **Edit → Preferences → Add-ons**, open the drop-down menu at the top right, choose **Install from Disk**, select the ZIP and enable **Blender Easy Lens**.
3. In a 3D Viewport, press **N** and open **Easy Lens → Start example → Star Circuit**. The example opens in a new scene in your file.
4. Click the portrait or press **Test tap** while the game says Ready. The crown appears and the score goes up. Wait 1.5 seconds and try again.
5. In **Visual logic → Edit graph**, change **Score → Points** to 5. Press **Reset**, then **Test tap** to see five points.

Garden, the bundled recording of a real person, runs offline. No account, tracking models or camera required. Save your Blender file to keep your scene and graph.

## Build a private Snapchat test

Install [Node.js and npm](https://nodejs.org/) and run these commands in Terminal or PowerShell.

```sh
npm install -g @snap/easylens-cli
easylens auth login
easylens --version
```

1. Return to Star Circuit. In **Easy Lens**, press **Check**. This checks your local selection or the meshes pinned in Live.
2. Optionally choose **Street** as the actor and enable **Render preview after build**. Install [FFmpeg](https://ffmpeg.org/download.html) for MP4 playback. Garden plays locally.
3. Press **Build Lens** and confirm. This sends the recipe to Snap. After the build, use **Play preview**, **Open in Easy Lens** or **Send to my Snapchat**. The phone push requires a separate confirmation. The add-on has no public publishing action.

If Blender cannot find the CLI, set **Easy Lens executable** in add-on preferences. Use `command -v easylens` on macOS or `where.exe easylens` on Windows to find it. See [Snap’s CLI package](https://www.npmjs.com/package/@snap/easylens-cli).

## What can I make?

| Start here | Try this | Where it runs |
| --- | --- | --- |
| Star Circuit | Tap or open your mouth to power up a pair of glasses | Blender and Easy Lens |
| Orbit liner, Bubble bot, Say WOW | Attach face accents, pulse a puppet mouth, animate 3D text | Blender Live |
| Duet brooch | Pin a medal to each performer's shoulder | Blender Live with body footage |
| Split halo | Stretch and rotate an orbit between two palms | Blender Live with hand footage |
| Solar mobile | Place a sculpture on a table and tap to spin | Local patch tracking, separate device placement |

**Live is a local approximation.** The Snap recipe supports rigid mesh parts, simple opaque materials, transforms and a subset of visual logic. Detailed hand and body attachments, depth maps, deformed geometry and image looks stay in Blender. For those assets, use the [GLB handoff](docs/compatibility.md#lens-studio-and-specs) and rebuild the interaction in Lens Studio.

## Optional tools

- [Track your own MP4 or camera](docs/guide.md#track-your-own-footage) with the separate Python worker. The offline starter does not need it.
- [Connect ComfyUI](docs/guide.md#use-comfyui) to run a trusted API workflow, choose a texture or mask, or import an embedded GLB. Try [ribbons.json](examples/ribbons.json) with a local ComfyUI server and no model downloads.
- [Share a graph, save a motion cache or trace a build](docs/guide.md#exchange-and-diagnostics).

## Beta and license

Tested locally with Blender 5.1.0 on macOS and Easy Lens CLI 0.2.104. Windows and Linux Blender sessions still need field testing. [Test coverage and limitations](docs/compatibility.md) · [Build from source](CONTRIBUTING.md)

Copyright Ibrahim Boona. Released under [GPL-3.0-or-later](LICENSE), for the add-on code. The Garden portrait uses [footage by Abderrahman Ait Ali](blender_easy_lens/data/CREDITS.md) under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Blender, Snap, ComfyUI, FFmpeg and the optional tracking models are separate projects with their own terms. This is an independent community add-on.
