# Build and test

The source directory is `blender_easy_lens/`. Use a recent CPython in the repository root.

```sh
python3 tools/build.py
python3 tests/test_release.py
```

Install `dist/BlenderEasyLens-0.9.2.zip` in a separate Blender profile. For the Blender tests, use a shell with Blender on PATH and the installed add-on visible in your Blender scripts directory.

```sh
blender --background --factory-startup --addons blender_easy_lens --python-exit-code 1 --python tests/blender.py
```

For an isolated profile, set `BLENDER_USER_SCRIPTS` to an empty folder and extract the add-on ZIP under its `addons/` subdirectory. Use a separate `BLENDER_USER_CONFIG` folder. Test in a disposable session. The test creates new scenes.

## Working on the add-on

- The preview starts in `live.py` and `preview.py`. The external worker starts in `tracker.py`. Keep Blender API calls on the main thread.
- `logic_nodes.py` compiles graph data. Keep `logic_core.py` and `logic_runtime.js` consistent. Append enum entries to preserve existing Blender files. Increment interchange versions when changing a serialized schema.
- `bake.py` creates the recipe. Only include compatible values. Keep build IDs, personal paths, actor data and auth material out of recipes and examples.
- `comfy_client.py` submits an explicitly selected workflow. Test it on a disposable local server with `examples/ribbons.json`.
- See [the portrait credit](blender_easy_lens/data/CREDITS.md) for sources and transformations. Run `python3 tools/pack_actor.py recording.mp4` with a portrait clip you have rights to use, FFmpeg and the optional worker installed. It replaces the two offline data files. Update attribution when changing the recording.

## Report a bug

Include the Blender version, OS, graphics device, CLI version if relevant, starting scene, and the shortest steps to reproduce. State whether the problem appeared in Blender Live, a Snap render or on a phone. Remove actor imagery, account details, local paths, signed URLs, project IDs and private prompts before sharing files.

## Verify a release

Run these commands from the folder containing the ZIP and its checksum. Windows users can compare `Get-FileHash BlenderEasyLens-0.9.2.zip -Algorithm SHA256` with the checksum file.

```sh
shasum -a 256 -c BlenderEasyLens-0.9.2.zip.sha256
gh attestation verify BlenderEasyLens-0.9.2.zip --repo boona13/Blender-Easy-Lens
```

The tagged workflow builds the archive from tracked files. The ZIP uses fixed timestamps and uncompressed entries so local builds can reproduce its digest. GitHub provenance covers the ZIP. It does not sign Blender or the optional third-party dependencies.
