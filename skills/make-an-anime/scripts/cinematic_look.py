"""Six-part cinematic look for Blender scenes (Blender 3.6 - 4.x, EEVEE legacy, EEVEE Next, Cycles).

Use inside Blender (execute_blender_code or blender --python):
    exec(open(PATH).read()); apply_all(ground="Road", glow_color=(0.1,1,0.35))
Every function is idempotent and returns a short report string.
"""
import bpy, math, random

def _bsdf(mat):
    return next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")

def _inp(node, *names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    return None

def _eevee_legacy(sc):
    return sc.render.engine == "BLENDER_EEVEE" and hasattr(sc.eevee, "use_bloom")

# 1. Procedural instancing -------------------------------------------------
def procedural_instancing(source_name, target_name, density=2.0, seed=1, scale=(0.6, 1.4), name="Instances"):
    """Source origin should be at its base. Scatter copies of `source_name` over the surface of `target_name` with Geometry Nodes
    (Distribute Points on Faces -> Instance on Points, random rotation/scale). One mesh in memory."""
    src = bpy.data.objects[source_name]; tgt = bpy.data.objects[target_name]
    # Geometry Nodes work in the target's local space: apply its scale so density is per real m2
    # and the copies are not squashed (looks the same, only the mesh data changes).
    if tuple(round(v, 6) for v in tgt.scale) != (1.0, 1.0, 1.0):
        if tgt.data.users > 1: tgt.data = tgt.data.copy()
        m = tgt.matrix_basis.copy(); loc, rot, scl = m.decompose()
        import mathutils
        tgt.data.transform(mathutils.Matrix.Diagonal((*scl, 1.0)))
        tgt.scale = (1.0, 1.0, 1.0)
    mod = tgt.modifiers.get(name) or tgt.modifiers.new(name, "NODES")
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree"); mod.node_group = ng
    if hasattr(ng, "interface"):
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    else:
        ng.inputs.new("NodeSocketGeometry", "Geometry"); ng.outputs.new("NodeSocketGeometry", "Geometry")
    N = ng.nodes; L = ng.links
    gi = N.new("NodeGroupInput"); go = N.new("NodeGroupOutput")
    dist = N.new("GeometryNodeDistributePointsOnFaces"); dist.inputs["Density"].default_value = density
    dist.inputs["Seed"].default_value = seed
    oi = N.new("GeometryNodeObjectInfo"); oi.inputs[0].default_value = src; oi.transform_space = "ORIGINAL"  # ignore where the source sits
    inst = N.new("GeometryNodeInstanceOnPoints")
    rr = N.new("FunctionNodeRandomValue"); rr.data_type = "FLOAT_VECTOR"
    rr.inputs["Max"].default_value = (0, 0, 6.2832)
    rs = N.new("FunctionNodeRandomValue"); rs.data_type = "FLOAT"
    rs.inputs[2].default_value = scale[0]; rs.inputs[3].default_value = scale[1]
    join = N.new("GeometryNodeJoinGeometry")
    L.new(gi.outputs[0], dist.inputs["Mesh"]); L.new(dist.outputs["Points"], inst.inputs["Points"])
    L.new(oi.outputs["Geometry"], inst.inputs["Instance"])
    L.new(rr.outputs[0], inst.inputs["Rotation"]); L.new(rs.outputs[1], inst.inputs["Scale"])
    L.new(gi.outputs[0], join.inputs[0]); L.new(inst.outputs[0], join.inputs[0]); L.new(join.outputs[0], go.inputs[0])
    src.hide_render = True; src.hide_viewport = True
    return f"instancing: {source_name} scattered on {target_name} (density {density})"

# 2. PBR textures (procedural, no downloads) -------------------------------
def pbr_material(mat, kind="asphalt", scale=8.0):
    """Give a material physically based detail: noise-driven base colour variation,
    roughness map and bump. kind: asphalt | concrete | metal | fabric | skin."""
    presets = {"asphalt": ((0.03,0.03,0.035),(0.07,0.07,0.075),0.55,0.9,0.0,0.35),
               "concrete": ((0.25,0.25,0.27),(0.4,0.4,0.42),0.75,0.95,0.0,0.25),
               "metal": ((0.5,0.5,0.55),(0.7,0.7,0.75),0.2,0.45,1.0,0.1),
               "fabric": (None,None,0.8,1.0,0.0,0.15),
               "skin": (None,None,0.45,0.6,0.0,0.05)}
    c1, c2, r0, r1, metal, bump_s = presets[kind]
    nt = mat.node_tree; b = _bsdf(mat); N = nt.nodes; L = nt.links
    base = tuple(b.inputs["Base Color"].default_value[:3])
    c1 = c1 or tuple(x*0.8 for x in base); c2 = c2 or tuple(min(1, x*1.15) for x in base)
    tc = N.new("ShaderNodeNewGeometry"); mp = N.new("ShaderNodeMapping"); mp.inputs["Scale"].default_value = (scale/10,)*3  # world space: no stretch on scaled objects
    nz = N.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 6; nz.inputs["Detail"].default_value = 8
    cr = N.new("ShaderNodeValToRGB"); cr.color_ramp.elements[0].color = (*c1, 1); cr.color_ramp.elements[1].color = (*c2, 1)
    rr = N.new("ShaderNodeMapRange"); rr.inputs["To Min"].default_value = r0; rr.inputs["To Max"].default_value = r1
    bp = N.new("ShaderNodeBump"); bp.inputs["Strength"].default_value = bump_s
    L.new(tc.outputs["Position"], mp.inputs["Vector"]); L.new(mp.outputs[0], nz.inputs["Vector"])
    L.new(nz.outputs["Fac"], cr.inputs["Fac"]); L.new(cr.outputs["Color"], b.inputs["Base Color"])
    L.new(nz.outputs["Fac"], rr.inputs["Value"]); L.new(rr.outputs["Result"], b.inputs["Roughness"])
    L.new(nz.outputs["Fac"], bp.inputs["Height"]); L.new(bp.outputs["Normal"], b.inputs["Normal"])
    b.inputs["Metallic"].default_value = metal
    return f"pbr: {mat.name} -> {kind}"

# 3. Planar reflections ----------------------------------------------------
def planar_reflections(ground_name, wetness=0.08):
    """Mirror-like wet ground: low roughness on the ground, a planar reflection probe on
    EEVEE legacy, screen-space/raytraced reflections on EEVEE Next; Cycles reflects natively."""
    sc = bpy.context.scene; g = bpy.data.objects[ground_name]; out = []
    for m in g.data.materials:
        b = _bsdf(m); r = b.inputs["Roughness"]
        if r.is_linked:
            mr = r.links[0].from_node
            if mr.type == "MAP_RANGE":
                mr.inputs["To Min"].default_value = 0.02; mr.inputs["To Max"].default_value = wetness + 0.25
        else:
            r.default_value = wetness
    ee = sc.eevee
    if hasattr(ee, "use_ssr"): ee.use_ssr = True; out.append("ssr")
    if hasattr(ee, "use_raytracing"): ee.use_raytracing = True; out.append("raytracing")
    if _eevee_legacy(sc) and not any(o.type == "LIGHT_PROBE" and o.data.type == "PLANAR" for o in sc.objects):
        bpy.ops.object.lightprobe_add(type="PLANAR", location=g.location)
        p = bpy.context.object; p.scale = (g.dimensions.x/2, g.dimensions.y/2, 1); out.append("planar probe")
    return "reflections: " + ", ".join(out or ["cycles native"])

# 4. Emissive glow ---------------------------------------------------------
def emissive_glow(mat, color, strength=6.0, bloom=0.08):
    """Make a material emit light and turn on bloom (EEVEE legacy) or compositor Glare (others)."""
    sc = bpy.context.scene; b = _bsdf(mat)
    _inp(b, "Emission Color", "Emission").default_value = (*color, 1)
    b.inputs["Emission Strength"].default_value = strength
    if _eevee_legacy(sc):
        sc.eevee.use_bloom = True; sc.eevee.bloom_intensity = bloom; sc.eevee.bloom_threshold = 0.9
        return f"glow: {mat.name} + bloom"
    _ensure_glare(sc); return f"glow: {mat.name} + compositor glare"

def _ensure_glare(sc):
    sc.use_nodes = True; nt = sc.node_tree
    if any(n.type == "GLARE" for n in nt.nodes): return
    rl = next((n for n in nt.nodes if n.type == "R_LAYERS"), None) or nt.nodes.new("CompositorNodeRLayers")
    comp = next((n for n in nt.nodes if n.type == "COMPOSITE"), None) or nt.nodes.new("CompositorNodeComposite")
    gl = nt.nodes.new("CompositorNodeGlare"); gl.glare_type = "FOG_GLOW"; gl.threshold = 0.9; gl.size = 8
    src = comp.inputs[0].links[0].from_socket if comp.inputs[0].is_linked else rl.outputs["Image"]
    nt.links.new(src, gl.inputs[0]); nt.links.new(gl.outputs[0], comp.inputs[0])

# 5. Volumetric light ------------------------------------------------------
def volumetric_light(density=0.006, anisotropy=0.3, color=(0.9, 1.0, 0.95)):
    """Atmospheric haze through the whole scene so lights cast visible beams (god rays)."""
    sc = bpy.context.scene; w = sc.world; w.use_nodes = True; nt = w.node_tree
    vs = next((n for n in nt.nodes if n.type == "PRINCIPLED_VOLUME"), None) or nt.nodes.new("ShaderNodeVolumePrincipled")
    vs.inputs["Density"].default_value = density; vs.inputs["Anisotropy"].default_value = anisotropy
    vs.inputs["Color"].default_value = (*color, 1)
    out = next(n for n in nt.nodes if n.type == "OUTPUT_WORLD"); nt.links.new(vs.outputs[0], out.inputs["Volume"])
    ee = sc.eevee
    for a, v in (("volumetric_tile_size", "8"), ("volumetric_samples", 64), ("use_volumetric_lights", True),
                 ("use_volumetric_shadows", True), ("volumetric_end", 60.0)):
        if hasattr(ee, a):
            try: setattr(ee, a, v)
            except Exception: pass
    return f"volumetrics: density {density}"

# 6. Colour gradient -------------------------------------------------------
def colour_gradient(top=(0.02, 0.0, 0.08), bottom=(0.05, 0.35, 0.18), grade=True):
    """Gradient sky (world background by height) plus a filmic teal/green grade in the compositor."""
    sc = bpy.context.scene; nt = sc.world.node_tree; N = nt.nodes; L = nt.links
    bg = next(n for n in N if n.type == "BACKGROUND")
    if not bg.inputs["Color"].is_linked:
        tc = N.new("ShaderNodeTexCoord"); sep = N.new("ShaderNodeSeparateXYZ"); cr = N.new("ShaderNodeValToRGB")
        cr.color_ramp.elements[0].position = 0.45; cr.color_ramp.elements[0].color = (*bottom, 1)
        cr.color_ramp.elements[1].position = 0.75; cr.color_ramp.elements[1].color = (*top, 1)
        mr = N.new("ShaderNodeMapRange"); mr.inputs["From Min"].default_value = -1; mr.inputs["From Max"].default_value = 1
        L.new(tc.outputs["Generated"], sep.inputs[0]); L.new(sep.outputs["Z"], mr.inputs["Value"])
        L.new(mr.outputs["Result"], cr.inputs["Fac"]); L.new(cr.outputs["Color"], bg.inputs["Color"])
    if grade:
        for vt in ("AgX", "Filmic"):
            try: sc.view_settings.view_transform = vt; break
            except TypeError: pass
        try: sc.view_settings.look = "AgX - Punchy" if sc.view_settings.view_transform == "AgX" else "Filmic - Medium High Contrast"
        except TypeError: pass
        sc.use_nodes = True; cn = sc.node_tree
        if not any(n.type == "COLORBALANCE" for n in cn.nodes):
            rl = next((n for n in cn.nodes if n.type == "R_LAYERS"), None) or cn.nodes.new("CompositorNodeRLayers")
            comp = next((n for n in cn.nodes if n.type == "COMPOSITE"), None) or cn.nodes.new("CompositorNodeComposite")
            cb = cn.nodes.new("CompositorNodeColorBalance")
            cb.lift = (0.97, 1.0, 1.04); cb.gamma = (0.98, 1.0, 1.02); cb.gain = (1.04, 1.02, 0.97)
            src = comp.inputs[0].links[0].from_socket if comp.inputs[0].is_linked else rl.outputs["Image"]
            cn.links.new(src, cb.inputs["Image"]); cn.links.new(cb.outputs[0], comp.inputs[0])
    return "gradient: sky + grade"

def apply_all(ground=None, glow_materials=(), glow_color=(0.1, 1.0, 0.35), scatter=None):
    """Run all six. scatter=(source_object, target_object) for instancing."""
    rep = []
    if scatter: rep.append(procedural_instancing(*scatter))
    if ground:
        for m in bpy.data.objects[ground].data.materials: rep.append(pbr_material(m, "asphalt"))
        rep.append(planar_reflections(ground))
    for m in glow_materials: rep.append(emissive_glow(bpy.data.materials[m], glow_color))
    rep.append(volumetric_light()); rep.append(colour_gradient())
    return rep
