# Creator guide

[Install the ZIP and try Star Circuit](../README.md#try-it-in-two-minutes) before connecting a camera or CLI.

![Star Circuit on the included Garden video in Blender](garden-preview.png)

Garden uses [a four-second excerpt by Abderrahman Ait Ali](../blender_easy_lens/data/CREDITS.md). The portrait plays in a loop, and the add-on draws the glasses and interactive score on top. Use Test tap for repeatable input. To test open-mouth gestures with a larger range, try your own expressive recording.

## Preview a mesh

Start in Object Mode with a wide 3D Viewport. Select one or more meshes, press **N → Easy Lens → Live Preview** and choose a placement. Showcase puts an object in front of the camera. Head follows the head. Face rig expects dimensions in centimeters, the chin at the origin, Z up and the front facing −Y. Tabletop uses a separate placement workflow.

Live pins the selected objects. You can select individual parts, change transforms and edit materials without rebuilding. To change the set, select all the parts you want and click **Rebind**. If the dock was closed, restart Live. Stop the preview before switching examples.

Pause on a pose and open **Studio tools → Freeze A**. Change a material and inspect the wipe or difference at that frame. Tracking takes hold up to ten seconds of landmarks in memory. These takes do not contain camera pictures. A motion cache is a different tool for saving mesh animation.

## Track your own footage

Install FFmpeg on your PATH. Check with `ffmpeg -version`. Install 64-bit CPython 3.12 and download the [tagged source archive](https://github.com/boona13/Blender-Easy-Lens/archive/refs/tags/v0.9.2.zip). Extract the archive and open a terminal in the directory containing `requirements.txt`.

On macOS or Linux run

```sh
python3.12 tools/setup_tracking.py
```

On Windows try

```powershell
py -3.12 tools/setup_tracking.py
```

The installer downloads three Google MediaPipe models, verifies their SHA-256 hashes and installs the pinned Python packages in `~/.blender-easy-lens/Tracking/venv`. It leaves Blender's Python untouched. A platform without compatible wheels can still use Garden. If the worker fails, rerun the installer in a terminal and use its printed path for **Tracking Python** in add-on preferences.

1. Restart Blender. Use **Live Preview → Track MP4** and choose a local clip with permission to use it. For two people in landscape video, enable **Body tracking → Fit next video or camera** first. Clips are sampled at 24 Hz for up to 30 seconds. Leave around 1 GB of temporary disk space per full-length decoded clip.
2. For a webcam, select **Camera**, confirm and grant system access if prompted. **End camera** closes the input. Try a well-lit shot with the wrists and shoulders in frame.
3. In **Hand tracking** inspect joints or depth. Use **Part anchors** on a single selected mesh to follow a joint, a face landmark, a body joint or the span between palms. For Split halo, show both hands at once. Losing either hand hides the halo.
4. In **Body tracking** choose A, B or Both. Check joints and masks before tuning depth. Slots can swap if a performer disappears. The **Duet brooch** example uses an individual part anchor for both performers.

### Table and depth

Track an MP4 with a textured flat surface. Select Tabletop, pause, click **Place** and pick a point in the dock. **Track patch** follows it in the clip. The grid, shadow and clipping plane help judge scale. A patch can drift or disappear on blank, reflective or fast-moving surfaces.

For a registered 450-pixel-wide portrait, enter the horizontal focal length in pixels. For a different image width, rescale the focal length after cropping. Set the distance in centimeters and tune tilt and heading. The FOV readout follows the focal length.

In **Creator tools**, choose a still image under **Static foreground**. Align the map to the portrait first and set the image color space to Non-Color. The red channel multiplied by **White depth (cm)** gives the positive camera depth. Black is empty. A white cutout at 5 cm acts as a foreground matte. The add-on samples up to 112 × 200 cells. Clear the image before exporting. It stays fixed when the clip moves.

## Use ComfyUI

Open a local [ComfyUI](https://www.comfy.org/) server. The default URL is `http://127.0.0.1:8188`. To change it, open **Preferences → Add-ons → Blender Easy Lens → ComfyUI URL**. Remote endpoints require HTTPS. Authentication headers, embedded credentials, query strings and redirects are unsupported.

1. Select a UV-mapped mesh with an active material slot and a Principled BSDF connected directly to Material Output. Blender's default cube with a material is enough. Start Live Preview.
2. Download [ribbons.json](../examples/ribbons.json) from the source archive. Open **Creator tools → Send API JSON** and choose the file. The file picker submits the workflow on confirmation. It generates two striped textures with core nodes. [swatch.json](../examples/swatch.json) is a one-color connection test.
3. After the job finishes, press **Look** beside each output. In **ComfyUI looks** use the arrows to switch between them. **Mask** adds a single grayscale opacity image to the starting look. The images are packed into material copies. Save the Blender file to keep them.
4. Try **New tap selector graph** to cycle looks on tap. To use files without a server, choose **ComfyUI looks → Add output images**. To bring in a 3D output, select **Import trusted GLB** and rebind the imported objects.

Use a workflow exported in ComfyUI API format with a Save Image node or compatible saved output. Only send JSON you trust to a server you control. Workflows can contain prompts, file references, embedded data or secrets and may execute custom nodes. The bridge does not upload your scene or actor. It monitors the queue and fetches up to eight saved outputs. Results are in a temporary directory accessible through **Open temporary results**. Copy original files you need before the system cleans up.

Cancel requests deletion of this prompt if still queued. Running jobs continue on the server. Closing Blender ends monitoring. If you see an HTTP error, check the server console, API format, missing nodes and port. A private server with its own certificate may need a trusted CA in Blender’s Python.

## Build an interaction

In **Visual logic**, use the plus menu for a starter graph. Open **Edit graph**. Connect the output of a trigger to a condition, both branches to actions or state changes, and a timer to the reset path. Each timer has a separate cancel input. Use **Test tap**, **Step** and **Reset** while watching the trace and score. A score change can re-evaluate earlier inputs, so reset when testing a new rule.

Star Circuit starts in Ready. Both Tap and Mouth pass through the same Ready condition. A successful input adds a point, sets Charged and shows the star collection. A timer returns the game to Ready and hides the collection after 36 ticks. A second tap during Charged is ignored. On the phone, keep your mouth closed to isolate the tap.

## Exchange and diagnostics

- **Save logic / Load logic** in Creator tools exchanges a versioned data-only JSON graph. It creates a new node group. Relink missing meshes and collections by name and use **Check for Snap** to focus a node with an invalid setting. This check covers graph compatibility. **Check** also evaluates the selected geometry and materials.
- **Capture motion** evaluates the scene range. Choose a short range first. **Save motion cache** writes a ZIP containing `take.json` with frames, object names and world matrices plus NumPy arrays for positions, triangles, material indices, normals and active UVs where present. Instances share geometry per frame. It is a data export for tools, with no cache importer or Snap playback.
- **Save JSON** exports a local recipe. **Check with Snap** submits an online catalog check. **Build Lens** submits the recipe for a private build. Both ask for confirmation. **Show files** opens the temporary build folder. Keep build receipts and identifiers private. Check the current recipe again after edits and rebuild before sending changes.
- For experimental event logging, enable the Snap state HUD and **Diagnostic input strip** before building. Load the uncropped 9:16 diagnostic MP4 and select **Decode input strip to JSON**. Five 5-bit counters record tap, mouth, smile, brow and palm events at 24 Hz for subscribed inputs. The output reports counts between readable frames. Multiple events can coalesce and counters wrap at 32. Disable the strip for normal builds.
- The Snap/Live wipe requires matching local actor footage and a corresponding render. The public download contains the local Garden recording only. The actor clips and sidecars used for the filmed comparison are excluded.

## Removing the add-on

Stop Live and disable or remove the add-on in Preferences. The optional worker lives separately in your home directory. Back up anything you added there before removing the worker. Blender files, downloaded outputs and saved recipes remain where you saved them.
