# Helpers shared by the tests: a fake IVAO MTL on disk, running create_vmr.py on it, reading VMR files and
# running the GUI server. Standard library only.

import atexit
import contextlib
import importlib
import io
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The GUI keeps its files in the user's AppData. The tests (and the programs they start) use a temporary folder
# instead, so that they never read or change the real settings and rules of whoever runs them.
DATA_DIR = tempfile.mkdtemp(prefix="ivao-vmr-tests-")
os.environ["IVAO_VMR_GUI_DATA_DIR"] = DATA_DIR
atexit.register(shutil.rmtree, DATA_DIR, True)

import create_vmr  # noqa: E402
import vmr_gui  # noqa: E402


def livery(title, texture, ui_type, name, catalog=None, quoted=True):
    """One [fltsim.N] section of a fake aircraft.cfg (catalog: the number written into texture.<X>/ivao.ini)."""
    return {"title": title, "texture": texture, "ui_type": ui_type, "ui_variation": name, "catalog": catalog, "quoted": quoted}


def write_model(airplanes, folder, liveries, version_bug=False, encoding="utf-8", newline="\n", extra=""):
    """Writes SimObjects/Airplanes/<folder>/aircraft.cfg (and the ivao.ini of each texture folder) and returns
    the path of the aircraft.cfg. version_bug adds the broken "VERSION]" header the MTL sometimes has."""
    model_dir = Path(airplanes) / folder
    model_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, entry in enumerate(liveries):
        q = '"' if entry["quoted"] else ""
        lines += ["[fltsim.%d]" % i, "title=%s%s%s" % (q, entry["title"], q), 'texture="%s"' % entry["texture"],
                  'ui_type="%s"' % entry["ui_type"], 'ui_variation="%s"' % entry["ui_variation"], ""]
        if entry["texture"] and entry["catalog"]:
            tex = model_dir / ("texture." + entry["texture"])
            tex.mkdir(exist_ok=True)
            (tex / "ivao.ini").write_text("[IVAO]\nmtl_version = %d\nfile_version = 1\n" % entry["catalog"], encoding="utf-8")
    if version_bug:
        lines += ["VERSION]", "major=1", ""]
    cfg = model_dir / "aircraft.cfg"
    cfg.write_bytes((newline.join(lines) + extra).encode(encoding))
    return cfg


# The fake MTL most tests use. Every line is a case the rules have to handle.
LIVERIES = {
    "IVAO_A320": [
        livery("A320AAF", "AAF", "A320", "Aigle Azur (AAF)", 110),
        livery("A320AAF2", "AAF2", "A320", "Aigle Azur (old) (AAF)", 111),          # special
        livery("A320AAFWL", "AAFWL", "A320", "Aigle Azur (Sharklets) (AAF)", 116),  # neutral qualifier: standard
        livery("A320XYZ2", "XYZ2", "A320", "Xyz Air (retro) (XYZ)", 112),           # only special: kept
    ],
    "IVAO_B737": [
        livery("B737EZY", "EZE", "B737", "EasyJet (EZY)", 103),                     # texture typo
        livery("B737ZZZWL7", "ZZZWL7", "B737", "Las Vegas Sands (winglets) (BBJ)", 104),
        livery("B737ZZZ", "ZZZ", "B737", "Privately Owned", 105),                   # left out
        livery("B737", "default", "B737", "Boeing House (BOE)", 106),               # type-only
    ],
    "IVAO_C172": [livery("C172", "", "C172", "Cessna 172", None)],                  # no texture: type-only, no ivao.ini
    "IVAO_F100": [
        livery("F100DLA", "DAL", "F100", "Air Dolomiti (DLA)", 101),                # catalog code wins
        livery("F100KLM", "KLM", "F100", "KLM Cityhopper (KLM)", 102),
    ],
    "IVAO_F14": [
        livery("F14@UN", "@UN", "F14", "United States Navy 'SD' (USN)", 107),
        livery("F14@IR", "@IR", "F14", "Iran Air Force", 108),                      # no code; the F14 has no plain model: fallback
    ],
    "IVAO_HAR": [
        livery("HARRN", "RN", "HAR", "Royal Navy", 113),                            # 2-letter texture: left out
        livery("HAR", "HAR", "HAR", "AV-8 Harrier", 117),                           # plain model, texture = type: type-only
    ],
    "IVAO_A388": [
        livery("A388UAE", "UAE", "A388", "Emirates (UAE)", 118),
        livery("A388UAE2", "UAE2", "A388", "Emirates (UAE) (NBA)", 119),            # airline code in an earlier bracket
    ],
    "IVAO_A359": [
        livery("A359DLH", "DLH", "A359", "Lufthansa (DLH)", 121),
        livery("A359AIB", "AIB", "A359", "Airbus Industries (AIB)", 122),           # house livery: AIB rule and the fallback of the A359
    ],
    "IVAO_H25B": [
        livery("H25BABC", "ABC", "H25B", "Abc Jets (ABC)", 123),
        livery("H25BZZZ", "ZZZ", "H25B", "Hawker 800 (White)", 124),                 # white, named after the aircraft: plain model, type-only
    ],
    "IVAO_GLF3": [
        livery("GLF3@UL", "@UL", "GLF3", "United States Air Force (C-20B)", 125),   # military, and the type has a civil no-code livery: left out
        livery("GLF3ZZZ", "ZZZ", "GLF3", "Gulfstream G-III", 126),                  # no code, no plain model: the civil fallback
    ],
    "IVAO_ZZZZ": [
        livery("ZZZZSHP", "SHP", "ZZZZ", "Blimp IVAO 25th Anniversary", 114),       # type ZZZZ: type-only
        livery("ZZZZHAB", "HAB", "ZZZZ", "IVAO Hot Air Balloon", 115),
        livery("ZZZZ", "dummy", "ZZZZ", "No Model (Invisible)", 120),               # invisible model: left out
    ],
}
ALL_TITLES = [entry["title"] for entries in LIVERIES.values() for entry in entries]
LEFT_OUT = {"B737ZZZ", "HARRN", "ZZZZ", "GLF3@UL"}
# the type-only fallback rules of the types without a plain model (see type_fallbacks in create_vmr.py)
FALLBACKS = {"F14": ("F14@IR",), "A359": ("A359AIB",), "GLF3": ("GLF3ZZZ",)}


def make_mtl(root, version_bug=True):
    """The fake MTL in <root>: SimObjects/Airplanes with the LIVERIES, an AI_Sounds folder without
    aircraft.cfg (like the real MTL) and an mtl.dat."""
    root = Path(root)
    airplanes = root / "SimObjects" / "Airplanes"
    for folder, entries in LIVERIES.items():
        write_model(airplanes, folder, entries, version_bug=version_bug)
    (airplanes / "AI_Sounds").mkdir()
    (root / "mtl.dat").write_text("C172,Cessna 172, with a comma,0.0,0.0,9999\r\nbroken line\r\n,no id,0,0,5\r\n", encoding="utf-8")
    return root


# Model files with the ground handling some MTL models have built in (see "Ground handling" in create_vmr.py), in
# the compact form of the MTL's model.gltf. Each value is (top-level node names, BOM). Every node also gets a child,
# so that the tests see the nodes under the top-level ones stay in the file. The real cases:
GROUND_HANDLING_MODELS = {
    # one "groundservice" node with all the vehicles; in the B738 the PILOT_0 / PILOT_1 nodes are under it (the drivers)
    "SimObjects/Airplanes/IVAO_B738/model/model.gltf": (["Aircraft", "groundservice"], False),
    # two of them in the A359
    "SimObjects/Airplanes/IVAO_A359/model/model.gltf": (["groundservice", "node_0", "groundservice_front"], False),
    # "groundservice.002" in a model folder of another name, here with a BOM
    "SimObjects/Airplanes/IVAO_B753_AIG/model.pw-normal/model.gltf": (["nav_red", "groundservice.002"], True),
    # only chocks and cones (A332 and A333 with GE engines), a ladder in the Rafale
    "SimObjects/Airplanes/IVAO_A332_GE/model/model.gltf": (["fuse", "chocksandcones"], False),
    "SimObjects/Airplanes/IVAO_RFAL/model/model.gltf": (["Canopy", "ladder"], False),
}
# Models without built-in ground handling: never changed. The C25C has the simulator's fuel and power cables
# (GROUND_FuelPipe), which belong to the aircraft, and a node called "groundservice" under "Body" that is not at
# the top of the scene (see gltf_bytes).
OTHER_MODELS = {
    "SimObjects/Airplanes/IVAO_A320/model/model.gltf": (["Aircraft", "logo_left"], False),
    "SimObjects/Airplanes/IVAO_C25C/model/CJ4_LOD00.gltf": (["GROUND_FuelPipe", "Body"], False),
}
GROUND_HANDLING_ROOTS = {"groundservice", "groundservice_front", "groundservice.002", "chocksandcones", "ladder"}


def gltf_bytes(roots, bom=False):
    """A small model.gltf with the top-level nodes roots, each with one child. The child of "groundservice" is
    PILOT_0 (the driver of the fuel truck in the B738), the child of "Body" is a node called "groundservice"
    that is not at the top, so it is not the ground handling. The numbers are written the way the MTL's files
    have them (17 digits), which the json module would write differently."""
    child_names = {"groundservice": "PILOT_0", "Body": "groundservice"}
    nodes = []
    scene = []
    for name in roots:
        scene.append(len(nodes))
        nodes.append('{"children":[%d],"name":"%s"}' % (len(nodes) + 1, name))
        nodes.append('{"mesh":0,"name":"%s","translation":[0.16666666666666667,-0.29521000385284426,1.0]}' % child_names.get(name, name + "_child"))
    text = ('{"accessors":[{"bufferView":0,"componentType":5126,"count":2,"min":[0.0],"max":[0.16666666666666667],"type":"SCALAR"}],'
            '"asset":{"generator":"Khronos glTF Blender I/O","version":"2.0"},"extensionsUsed":["ASOBO_asset_optimized"],'
            '"nodes":[' + ",".join(nodes) + '],"scene":0,"scenes":[{"name":"Scene","nodes":[' + ",".join(str(i) for i in scene) + ']}],'
            '"meshes":[{"name":"m","primitives":[]}]}')
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


def make_ground_handling_mtl(root, layout=True):
    """The fake MTL (make_mtl) with the model files above and a layout.json that lists them, like the MTL's."""
    root = make_mtl(root, version_bug=False)
    content = []
    for name, (roots, bom) in sorted({**GROUND_HANDLING_MODELS, **OTHER_MODELS}.items()):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gltf_bytes(roots, bom))
        content.append({"path": name, "size": path.stat().st_size, "date": 133891175360000000 + len(content)})
    content.append({"path": "mtl.dat", "size": (root / "mtl.dat").stat().st_size, "date": 133037479380000000})
    if layout:
        import json
        (root / "layout.json").write_text(json.dumps({"content": content}, indent=2), encoding="utf-8", newline="\n")
    return root


def run_script(models_directory, output_directory, **settings):
    """Runs the generation part of create_vmr.py (main()) with fresh globals. Returns (module, printed text)."""
    script = importlib.reload(create_vmr)
    script.models_directory = str(models_directory)
    script.output_directory = Path(output_directory)
    for name, value in settings.items():
        setattr(script, name, value)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        script.main()
    return script, out.getvalue()


def read_rules(path):
    """The rules of a VMR file as (callsign, type, (models...)) tuples, in file order."""
    return [(r["callsign"], r["type"], tuple(r["models"])) for r in vmr_gui.parse_vmr(Path(path).read_text(encoding="utf-8"))]


def gui_rules(library, standard_only):
    return [(r["callsign"], r["type"], tuple(r["models"])) for r in library.mtl_rules(standard_only)]


class TempDirTestCase(unittest.TestCase):
    """A test case with a fresh temporary folder in self.tmp."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


class ServerTestCase(unittest.TestCase):
    """Runs the GUI server on a free port for the whole class, with the fake MTL as models folder
    (make_fake_mtl: the function that writes it, make_mtl unless a test class needs another one)."""
    make_fake_mtl = staticmethod(lambda root: make_mtl(root))

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.mtl = cls.make_fake_mtl(cls.tmp / "IVAO_MTL")
        cls.out = cls.tmp / "out"
        cls.app = vmr_gui.App(cls.mtl, cls.out)
        vmr_gui.Handler.app = cls.app
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), vmr_gui.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        """Returns (status, headers, body bytes)."""
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def post_json(self, path, data):
        import json
        return self.request("POST", path, json.dumps(data), {"Content-Type": "application/json"})
