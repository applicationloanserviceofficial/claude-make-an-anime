# Blender cinematic look (always on)

Every Blender scene, shot or animation made with this skill gets all six techniques before its final render,
unless the user drops one: procedural instancing, PBR textures, planar reflections, emissive glow,
volumetric light and colour gradient.

Run `scripts/cinematic_look.py` inside Blender (Blender MCP `execute_blender_code`):

```python
exec(open("${CLAUDE_SKILL_DIR}/scripts/cinematic_look.py").read())
apply_all(ground="Road", glow_materials=["neon", "title"], scatter=("LampPost", "Kerb"))
```

Check one rendered frame, tune (haze density 0.003-0.01, glow strength, wetness), then render the whole shot.
Report the six result lines to the user. Full guide: the `blender-cinematic-look` skill.
