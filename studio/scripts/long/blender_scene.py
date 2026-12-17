"""Tokyo 503 long-form stills made in Blender (no AI images, no network).

blender -b -P blender_scene.py -- <theme> <seed> <out.png> [W H samples]
themes: anime (red-moon night, cloaked figures, crows, rooftops), gaming (neon city, towers, cars, palms),
garden (balcony, pots, leafy plants, railing, warm sun). The seed varies camera, layout, colours and props so
every scene of a video gets its own frame while the look stays one style.
"""
import bpy, math, random, sys

argv = sys.argv[sys.argv.index("--") + 1:]
theme, seed, out = argv[0], int(argv[1]), argv[2]
W = int(argv[3]) if len(argv) > 3 else 1920
H = int(argv[4]) if len(argv) > 4 else 1080
SAMPLES = int(argv[5]) if len(argv) > 5 else 48
R = random.Random(seed)

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = SAMPLES
sc.cycles.use_denoising = False
sc.render.resolution_x, sc.render.resolution_y = W, H
sc.render.filepath = out
sc.render.image_settings.file_format = "PNG"
sc.view_settings.view_transform = "Filmic"
sc.view_settings.look = "Medium High Contrast"


def mat(name, color, emit=0.0, rough=0.5, metal=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emit
    return m


def obj(kind, loc, scale, m, rot=(0, 0, 0), **kw):
    getattr(bpy.ops.mesh, "primitive_%s_add" % kind)(location=loc, rotation=rot, **kw)
    o = bpy.context.object; o.scale = scale
    o.data.materials.append(m)
    if kind in ("uv_sphere", "ico_sphere", "cylinder", "cone"):
        bpy.ops.object.shade_smooth()
    return o


def sky(top, bottom, strength=1.0):
    w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
    nt = w.node_tree; nt.nodes.clear()
    tc = nt.nodes.new("ShaderNodeTexCoord"); sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB"); bg = nt.nodes.new("ShaderNodeBackground")
    outn = nt.nodes.new("ShaderNodeOutputWorld")
    ramp.color_ramp.elements[0].color = (*bottom, 1); ramp.color_ramp.elements[1].color = (*top, 1)
    ramp.color_ramp.elements[0].position = 0.45; ramp.color_ramp.elements[1].position = 0.75
    nt.links.new(tc.outputs["Generated"], sep.inputs[0]); nt.links.new(sep.outputs["Z"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], bg.inputs[0]); nt.links.new(bg.outputs[0], outn.inputs[0])
    bg.inputs[1].default_value = strength


def camera(loc, target, lens=35):
    bpy.ops.object.camera_add(location=loc); c = bpy.context.object; c.data.lens = lens
    bpy.ops.object.empty_add(location=target); t = bpy.context.object
    k = c.constraints.new("TRACK_TO"); k.target = t; k.track_axis = "TRACK_NEGATIVE_Z"; k.up_axis = "UP_Y"
    sc.camera = c


def light(kind, loc, energy, color=(1, 1, 1), size=1.0, rot=(0, 0, 0)):
    bpy.ops.object.light_add(type=kind, location=loc, rotation=rot)
    l = bpy.context.object.data; l.energy = energy; l.color = color
    if kind in ("AREA",): l.size = size
    if kind == "SUN": l.angle = math.radians(size)


def figure(x, y, m, h=1.8, cloak=True, face=0.0):
    """A stylised cloaked silhouette: cone body, sphere head, spiky hair."""
    obj("cone", (x, y, h * 0.42), (0.42 * h / 1.8, 0.42 * h / 1.8, h * 0.42), m, vertices=24)
    obj("uv_sphere", (x, y, h * 0.92), (0.16 * h / 1.8,) * 3, m)
    for i in range(5):
        a = i / 5 * math.tau + face
        obj("cone", (x + 0.1 * math.cos(a), y + 0.1 * math.sin(a), h * 0.98), (0.05, 0.05, 0.14), m,
            rot=(math.cos(a) * 0.9, math.sin(a) * 0.9, 0), vertices=6)


def crow(x, y, z, m, s=0.35):
    b = obj("uv_sphere", (x, y, z), (s * 0.5, s * 0.25, s * 0.2), m)
    for side in (-1, 1):
        obj("cube", (x, y + side * s * 0.55, z + s * 0.05), (s * 0.35, s * 0.5, 0.01), m,
            rot=(side * R.uniform(0.2, 0.6), 0, 0))


def anime():
    moon_red = R.random() < 0.7
    sky((0.02, 0.0, 0.02), (0.25, 0.03, 0.05) if moon_red else (0.05, 0.05, 0.15), 0.6)
    black = mat("black", (0.01, 0.01, 0.012), rough=0.8)
    roof = mat("roof", (0.06, 0.04, 0.05), rough=0.7)
    mc = (1.0, 0.12, 0.05) if moon_red else (0.95, 0.92, 0.8)
    moon = mat("moon", mc, emit=3.0 if moon_red else 6.0)
    obj("uv_sphere", (R.uniform(-8, 8), 60, R.uniform(14, 22)), (R.uniform(5, 8),) * 3, moon)
    ground = obj("plane", (0, 0, 0), (200, 200, 1), mat("ground", (0.03, 0.02, 0.03), rough=0.9))
    for i in range(R.randint(10, 18)):   # rooftops of a village in the distance
        x, y = R.uniform(-30, 30), R.uniform(12, 45)
        w, h = R.uniform(2, 5), R.uniform(2, 7)
        obj("cube", (x, y, h / 2), (w / 2, w / 2, h / 2), roof)
        obj("cone", (x, y, h + w * 0.35), (w * 0.8, w * 0.8, w * 0.35), roof, vertices=4, rot=(0, 0, math.pi / 4))
        if R.random() < 0.4:
            obj("uv_sphere", (x + w * 0.6, y - w * 0.6, h * 0.6), (0.25,) * 3,
                mat("lantern%d" % i, (1.0, 0.35, 0.08), emit=25.0))
    n = R.choice([1, 1, 2])
    for k in range(n):
        figure(-1.2 * (n - 1) + 2.4 * k, R.uniform(-1, 1), black, h=R.uniform(1.6, 2.0), face=R.uniform(0, 1))
    for i in range(R.randint(4, 10)):
        crow(R.uniform(-10, 10), R.uniform(8, 30), R.uniform(5, 14), black, R.uniform(0.3, 0.6))
    light("AREA", (0, 40, 12), 4000, mc, size=12)          # moon rim light
    light("AREA", (4, -6, 5), 150 if moon_red else 250, (0.5, 0.55, 1.0), size=4)
    ang = R.uniform(-0.5, 0.5)
    if R.random() < 0.6:   # hero shot: low angle on the figure, moon behind
        camera((R.uniform(-1.5, 1.5), -4.5, R.uniform(0.4, 1.0)), (0, 2, R.uniform(2.2, 3.2)), R.choice([24, 28]))
    else:                  # wide establishing shot of the village under the moon
        camera((10 * math.sin(ang), -12 * math.cos(ang), R.uniform(1.0, 3.5)), (0, 6, R.uniform(3, 7)), R.choice([24, 28, 35]))


def gaming():
    sky((0.05, 0.02, 0.15), (1.0, 0.35, 0.15), 0.9)
    road = mat("road", (0.02, 0.02, 0.03), rough=0.25, metal=0.2)
    obj("plane", (0, 0, 0), (300, 300, 1), road)
    glass = mat("glass", (0.05, 0.05, 0.09), rough=0.15, metal=0.6)
    neons = [mat("n%d" % i, c, emit=18) for i, c in enumerate([(1, 0.1, 0.6), (0.1, 0.8, 1), (1, 0.55, 0.05), (0.6, 0.2, 1)])]
    for i in range(R.randint(30, 50)):
        side = R.choice((-1, 1)); x = side * R.uniform(9, 40); y = R.uniform(-5, 120)
        w, h = R.uniform(3, 7), R.uniform(8, 45)
        obj("cube", (x, y, h / 2), (w / 2, w / 2, h / 2), glass)
        nm = R.choice(neons)
        for k in range(R.randint(2, 6)):
            obj("cube", (x - side * (w / 2 + 0.05), y, R.uniform(2, h)), (0.05, w * 0.45, 0.08), nm)
    trunk = mat("trunk", (0.12, 0.07, 0.04)); leaf = mat("leaf", (0.02, 0.15, 0.05))
    for i in range(R.randint(6, 12)):
        side = R.choice((-1, 1)); x, y = side * R.uniform(5.5, 7.5), R.uniform(0, 80)
        obj("cylinder", (x, y, 3), (0.18, 0.18, 3), trunk, vertices=10)
        for k in range(7):
            a = k / 7 * math.tau
            obj("cube", (x + 1.2 * math.cos(a), y + 1.2 * math.sin(a), 6), (1.3, 0.25, 0.03), leaf, rot=(0.0, -0.35, a))
    for i in range(R.randint(3, 7)):   # cars with head/tail lights
        lane = R.choice((-2.2, 2.2)); y = R.uniform(2, 60)
        body = mat("car%d" % i, R.choice([(0.8, 0.05, 0.05), (0.9, 0.9, 0.9), (0.05, 0.05, 0.05), (1, 0.6, 0)]), rough=0.2, metal=0.7)
        obj("cube", (lane, y, 0.55), (0.9, 2.1, 0.4), body); obj("cube", (lane, y - 0.3, 1.05), (0.8, 1.1, 0.3), glass)
        for sx in (-0.6, 0.6):
            obj("uv_sphere", (lane + sx, y - 2.12, 0.6), (0.12,) * 3, mat("hl%d%s" % (i, sx), (1, 0.95, 0.8), emit=40))
            obj("uv_sphere", (lane + sx, y + 2.12, 0.6), (0.1,) * 3, mat("tl%d%s" % (i, sx), (1, 0.05, 0.05), emit=30))
    obj("uv_sphere", (R.uniform(-20, 20), 200, 18), (25,) * 3, mat("sun", (1, 0.45, 0.15), emit=6))
    light("SUN", (0, 0, 10), 1.5, (1, 0.6, 0.4), size=2, rot=(math.radians(80), 0, math.radians(180)))
    camera((R.uniform(-3, 3), -14, R.uniform(1.2, 6)), (R.uniform(-2, 2), 40, R.uniform(3, 10)), R.choice([24, 28, 35]))


def garden():
    sky((0.25, 0.45, 0.85), (0.85, 0.75, 0.6), 0.55)
    tile = mat("tile", (0.75, 0.68, 0.6), rough=0.6)
    obj("plane", (0, 0, 0), (6, 4, 1), tile)
    wall = mat("wall", (0.92, 0.88, 0.8), rough=0.9)
    obj("cube", (0, 4.1, 2), (6, 0.1, 2), wall)
    rail = mat("rail", (0.15, 0.15, 0.17), rough=0.3, metal=0.8)
    obj("cube", (0, -3.9, 1.05), (6, 0.04, 0.03), rail)
    for i in range(25):
        obj("cube", (-6 + i * 0.5, -3.9, 0.52), (0.015, 0.015, 0.52), rail)
    city = mat("city", (0.8, 0.75, 0.68), rough=0.9)
    for i in range(14):
        obj("cube", (R.uniform(-60, 60), R.uniform(-80, -35), 0), (R.uniform(3, 8), R.uniform(3, 8), R.uniform(6, 30)), city)
    pots = [mat("pot%d" % i, c, rough=0.7) for i, c in enumerate([(0.7, 0.3, 0.15), (0.85, 0.82, 0.78), (0.25, 0.35, 0.3), (0.55, 0.25, 0.1)])]
    greens = [mat("g%d" % i, c, rough=0.6) for i, c in enumerate([(0.08, 0.45, 0.08), (0.2, 0.55, 0.1), (0.05, 0.3, 0.06)])]
    red = mat("tomato", (0.85, 0.08, 0.03), rough=0.3)
    for i in range(R.randint(6, 11)):
        x, y = R.uniform(-4.5, 4.5), R.uniform(-2.5, 3.2); r = R.uniform(0.25, 0.5); h = R.uniform(0.4, 0.8)
        obj("cylinder", (x, y, h / 2), (r, r, h / 2), R.choice(pots), vertices=24)
        g = R.choice(greens)
        for k in range(R.randint(8, 16)):
            a = R.uniform(0, math.tau); d = R.uniform(0, r * 0.8)
            obj("uv_sphere", (x + d * math.cos(a), y + d * math.sin(a), h + R.uniform(0.05, 0.6)),
                (R.uniform(0.12, 0.25), R.uniform(0.08, 0.16), R.uniform(0.04, 0.08)), g, rot=(R.uniform(0, 1), R.uniform(0, 1), a))
        if R.random() < 0.3:
            for k in range(R.randint(3, 7)):
                obj("uv_sphere", (x + R.uniform(-r, r), y + R.uniform(-r, r), h + R.uniform(0.2, 0.7)), (0.07,) * 3, red)
    light("SUN", (0, 0, 10), 3.0, (1, 0.93, 0.8), size=3, rot=(math.radians(R.uniform(35, 60)), 0, math.radians(R.uniform(150, 210))))
    camera((R.uniform(-2.5, 2.5), R.uniform(-3.6, -3.0), R.uniform(0.9, 1.6)), (R.uniform(-1, 1), R.uniform(0.5, 2), 0.5), R.choice([24, 28]))


{"anime": anime, "gaming": gaming, "garden": garden}[theme]()
bpy.ops.render.render(write_still=True)
