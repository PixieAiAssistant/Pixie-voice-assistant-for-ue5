# Local assets — developer guide (2.3.3)

Pixie is an Unreal Engine assistant. The optional local asset pack produces static props and repeating surface materials. It does not replace artist review or promise rigging, animation, or game-ready hero assets.

## Windows setup and smoke test

1. Open a test project in Unreal Engine and enable the local asset generation setting in Pixie. The model pack uses its own runtime; choose a destination with enough disk space. Installation checks for an existing compatible Blender before downloading a portable copy. Read third-party terms before enabling.
2. Ask Pixie to generate a single-material stone statue and place it in the level. With local generation enabled it should call the local asset tool rather than invent a primitive substitute or use the second brain. Try a multi-material static prop for the longer route.
3. Check `Saved/PixieGenerated/LocalAssets/<job-id>/request.json`, `texture-route.json`, `timings.jsonl`, and `import.json`. `source=gemini_live` records the Live selection; the fallback records a local analysis reason. The short workflow should not execute V3 Albedo.
4. Check the actor, material, scale, LODs, collision, and normal map in Static Mesh Editor. Inspect under multiple lighting angles, and wait for texture mip residency before drawing quality conclusions. Generation and source texture details are approximate.
5. Try one reference image attached through the paperclip, then explicitly send a command. An attachment should not launch work by itself. Test pause/cancel and checkpoint resumption without closing unrelated applications.

The local model pack targets NVIDIA 12 GB VRAM or more and 16 GB system RAM; 8 GB is experimental and may still run out of memory. A real Windows UE 5.9 test with 16 GB VRAM and 16 GB system RAM completed both short and unique shapes. The earlier UE adapters exist, but this feature has not been run on each earlier editor version or physical 8/12 GB board.

## Pipeline boundaries

The router queues a GPU job. FLUX.2 Klein produces the reference; Pixie's configured Gemini Live model answers whether it has one texture or more in an isolated short session. The user conversation has priority, and after 25 seconds the CPU reference analysis is used when no valid answer arrives. The chosen route is saved atomically to the job checkpoint and reused on resume. The same decision applies to a user-supplied or photo-derived reference after the user approves the prepared image. The approved reference is sent to Google for this classification using the configured Gemini API key; the CPU assessor is only the fallback. Explicit unique mode is not overridden.

TripoSG creates coarse geometry, followed by conservative hidden shell cleanup and Direct3D-V3 refinement at 512/1024. CPU mesh cleanup and protected reduction preserve visible boundaries, then Blender packs UVs. The unique route uses V3 Albedo and multiple Marigold material estimates; the short route generates a tile with FLUX and one Marigold estimate and projects it across the surface. Both produce the same style of 2K PBR package and native high/low data. GPU model stages run sequentially; safeguards and stage checkpoints avoid unnecessary recomputation. No foreign applications are terminated to reclaim RAM. The models estimate appearance rather than measuring physical material values.

The Unreal bridge validates the project and imports a GLB with sRGB base color, linear metallic/roughness and normals. Where Geometry Script is available, a matching `Static.pxh` supplies high-poly geometry for validated UE native normal baking. The portable GLB retains its external bake, also used if native preparation fails. Adaptive LODs, collision and Nanite policy are applied on import. Successful placement is verified separately from successful asset creation.

The pinned model sources and downloads are in `agent/ml_manifest.json`, `agent/ml_runtime.json`, and `agent/v3_install.py`. Read the independent third-party license notices before distributing any of the components.

## Independent editor import check

Run from the repository root with a generated GLB; substitute an installed engine directory and repeat for each target version.

```powershell
.\tools\check_local_import.ps1 -Engine "<Unreal Engine directory>" -Glb "<generated Static.glb>"
```

This isolated commandlet fixture checks editor integration independently of the Live conversation. It does not validate voice recognition, visual quality, or hardware compatibility.
