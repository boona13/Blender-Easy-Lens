# What exports in 0.9.2

Blender Live runs locally. A Snap build creates a separate recipe from the visible, pinned meshes and a supported subset of the graph. Compare a render and check on a phone before relying on matching placement, timing or lighting.

| Feature | Blender Live | Private Easy Lens build |
| --- | --- | --- |
| Rigid meshes | Edit-mode updates, evaluated modifiers, transforms | Static evaluated geometry and sampled rigid transforms |
| Face | Head rig, individual anchors, expression-driven 468-point surface and multiple performers with tracking input | Head or face rig and a modeled depth occluder |
| Hands | Joint attachments, gestures, paired palms, double pinch, estimated hand depth | Open-palm event for supported graphs |
| Bodies | Two slots, joint anchors and silhouette mattes | Local only |
| Table | Placement, patch tracking, calibrated focal length, grid, shadow and a registered depth image | Device chooses a new placement. Local calibration, maps and patches do not travel |
| Materials | UV and image maps, alpha, light controls, shader inspection, procedural baking and ComfyUI look switching | Opaque, unlinked Principled values or solid material colors |
| Motion | Evaluated captures, instances, grip and expression scrubbing | Rigid transforms. Shape keys and armatures need a separate asset pipeline |
| Logic | Triggers, conditions, actions, timers, cooldowns, scores, state changes and tracing | Full-screen taps, start, intervals, open mouth, smile, brows, palm, discrete conditions and compatible actions |
| Feedback | Preview HUD, test taps, stepping and A/B tools | Optional state and score canvas. The diagnostic input strip is experimental |

## Limits to design around

- Select 1–96 visible mesh objects. Keep geometry below 24,000 triangles and each material group within 4,096 vertices. The controller budget is 950,000 characters. Apply negative scales and remove shear.
- Keep baked transforms within 240 samples. The local motion cache allows 240 frames, 192 MiB of estimated geometry, 105,000 triangles and 1,024 entries per frame. Test nested instancing on a short range. The cache stores the active UV set and material indices, without shader graphs.
- Logic uses a 24 Hz clock. Graphs allow 128 nodes and 512 links. Use a timer's repeat setting or an interval trigger instead of a cycle. A Snap trigger needs an entry edge and one hold frame. Custom tap rectangles, continuous tracking conditions and Next look are local.
- A color or opacity map is a Live feature. A bake can make a complex material easier to preview. The recipe cannot embed the baked texture. Intersecting transparent surfaces and reflected environments can differ from a Blender render.
- Fast motion, occlusion and matching clothing can destabilize performer IDs. Depth from RGB is approximate. A supplied depth map is a static camera-aligned input. There is no depth-sensor stream or cross-session world map.
- The desktop preview supports camera input through the optional worker. Check camera permissions locally. Garden supplies measured face signals from a real recording. Use your own footage for hand or body tests. The filmed comparison used a separate local library with matched source clips.

## Lens Studio and Specs

Use **Creator tools → Export selected to GLB** for an editable asset handoff. Select only the assets intended for export. Enable Blender’s glTF 2.0 importer/exporter if the command is unavailable. The file uses Blender’s regular glTF animation and material conversion. It does not include the Easy Lens controller, the preview camera, the tracking take or a Lens Studio project.

To prototype two-hand placement, try Split halo with a recording showing both hands. Its object uses the midpoint, roll and distance between two visible palms. A 24 cm span gives unit scale. Both detected hands can belong to different people. The Double pinch signal only fires when both hands report a pinch. For a tabletop, supply camera calibration and a registered depth image if available. These are local interaction prototypes.

For a device project, import the GLB into Lens Studio, check size and pivot, then connect the device’s own hand input and surface placement. Re-create state changes and verify loss of tracking, reacquisition, anchor persistence and frame rate on the target device. **This release has no SnapOS runtime, mapped-world export or verified Specs support.**

## Verification record

- Installed the ZIP into an isolated Blender 5.1.0 profile on macOS. Verified offline playback, all seven generated scenes, graph round trips, a rejected invalid graph, a registered matte, two-hand transforms, GLB export/reimport and mesh cache data.
- Installed the optional worker into an empty home folder. Tested local video input, a file-fed stream and an unedited two-performer clip. Both tracks were present in 168 of 168 frames of that particular clip. Presence alone does not prove identity stability. Physical webcam behavior remains unverified.
- Opened older development scenes and exercised materials, simulation, motion capture, head and body attachment, hand occlusion, masking, patch tracking and visual logic. Compared the local evaluator and JavaScript controller across 2,640 part frames. The legacy regression scenes and recordings are excluded from the public repository.
- Ran the example workflows on an isolated CPU ComfyUI instance and applied a downloaded texture through Blender. Tested refused connections and cancellation with other jobs queued on the same local server. Queue cancellation does not stop an already running prompt.
- Easy Lens CLI 0.2.104 passed strict **offline** validation for Star Circuit and its diagnostic variant. Earlier Star Circuit builds were exercised with Snap preview renders and a private phone test. The phone test confirmed one point, a blocked repeat tap and a successful tap after reset. The public ZIP was not sent to a phone. The five-counter strip has a synthetic decoding test and needs a fresh Snap render.
- The portable CI suite checks packaging and core behavior. Full Blender, GPU, camera, phone and Specs tests are outside that suite.
