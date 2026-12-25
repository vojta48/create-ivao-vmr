# This script creates a VMR file from the IVAO MTL model matching library.
# Run this script from the root folder of the MTL library "Packages/Community/IVAO_MTL"
# The output file is titled "ivaomtl.vmr" and is placed in this directory.
# Script by github.com/andrewward2001
# Changed and extended by the create-ivao-vmr contributors (https://github.com/vojta48/create-ivao-vmr).
# Licensed under the Apache License, Version 2.0; see the LICENSE and NOTICE files.

import configparser
import getopt
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path
import sys
import traceback
from collections import defaultdict

verbose = False
models_directory = "./SimObjects/Airplanes"
# All files are written to the folder the script is run from (the MTL folder), unless -p says otherwise.
output_directory = Path(".")
output_file = "ivaomtl.vmr"
log_file = "create_vmr.log"
lib = "ivao"
pause_at_end = True
# --remove-ground-handling takes the built-in ground vehicles out of the MTL models, --restore-ground-handling puts
# back what an earlier run took out (see "Ground handling" below). Without either, the models are not touched.
remove_ground_handling = False
restore_ground_handling = False
# For the IVAO library the script writes two files next to each other in output_directory:
#   <output_file>            the complete VMR with every livery
#   <stem>_standard.vmr      the VMR with the standard airline liveries only
# excluded_types = ["A4", "B1", "B2", "BE12", "BE35", "BE36", "BE40", "BE60", "C152", "C172", "C207"]

errored_files = []
fixed_files = []
special_titles = set()
# Every livery read from the MTL: livery_info[title] = (airline code or None, type, texture, name, standard)
livery_info = {}
# The type-only fallback rules of the types without a plain model: fallback_rules[type] = [titles] (see type_fallbacks)
fallback_rules = {}
special_skipped = 0
special_kept = 0
model_list_len = 0
texture_len = 0
airlines_len = 0
rules_len = 0
no_code_len = 0

# Everything printed to the console is also written to the log file, so the output can be read
# even when the script is started by double-clicking it and the window closes right away.
class Tee:
    def __init__(self, *streams):
        self.streams = streams
    def write(self, data):
        for stream in self.streams:
            try:
                stream.write(data)
                stream.flush()
            except Exception:
                pass
    def flush(self):
        for stream in self.streams:
            try:
                stream.flush()
            except Exception:
                pass

# The command line part (log file, options) runs only when the script is started directly.
# vmr_gui.py imports this file to reuse the livery rules below without running anything.
def parse_command_line():
    global verbose, models_directory, output_directory, output_file, lib, pause_at_end, remove_ground_handling, restore_ground_handling
    try:
        log = open(log_file, "w", encoding="utf-8")
        sys.stdout = Tee(sys.__stdout__, log)
        sys.stderr = Tee(sys.__stderr__, log)
        print("Log file: " + os.path.abspath(log_file))
    except OSError as err:
        print("Could not create log file " + log_file + ": " + str(err))

    argsList = sys.argv[1:]
    options = "d:o:vl:p:n"
    long_options = ['directory=', 'output=', 'verbose', 'library=', 'output-directory=', 'no-pause', 'remove-ground-handling', 'restore-ground-handling']

    try:
        arguments, values = getopt.getopt(argsList, options, long_options)

        for currentArgument, currentValue in arguments:
            if currentArgument in ("-d", "--directory"):
                models_directory = currentValue
                print("Reading from " + currentValue)
            elif currentArgument in ("-l", "--library"):
                if currentValue == "ivao":
                    lib = "ivao"
                elif currentValue == "aig":
                    lib = "aig"
                    output_file = "aig.vmr"
                else:
                    print("Error! Library can only be either \"ivao\" or \"aig\"")
                    exit()
            elif currentArgument in ("-o", "--output"):
                output_file = currentValue
            elif currentArgument in ("-v", "--verbose"):
                verbose = True
            elif currentArgument in ("-p", "--output-directory"):
                output_directory = Path(currentValue)
            elif currentArgument in ("-n", "--no-pause"):
                pause_at_end = False
            elif currentArgument == "--remove-ground-handling":
                remove_ground_handling = True
            elif currentArgument == "--restore-ground-handling":
                restore_ground_handling = True

        print("Output to: " + os.path.abspath(output_directory / output_file))
    except getopt.error as err:
        print(err)

# Creates the string that will be output on each new line of the VMR to act as a Rule.
# callsign: String referring to the 3-letter ICAO identifier used in a callsign (ex. AAL, DAL, UAL, BAW, etc.)
# type: String referring to the ICAO aircraft type identifier (ex. B738, A320, B77W)
# modeltitle: String referring to which model vPilot should load. This string must match the "title" entry under [fltsim.n] in the aircraft.cfg file
def build_rule(callsign, type, modeltitle):
    # <ModelMatchRule CallsignPrefix="BAW" TypeCode="B733" ModelName="F1UT2_733.BA.BA" />
    out = "<ModelMatchRule"

    # If the callsign is blank, "def" (default), or ZZZZ, then the rule isn't associated with an airline. By leaving out the "CallsignPrefix" vPilot will only match against the aircraft type and not the callsign.
    # The if statement is written this way because I am bad at python and this is the only way I could get it to work.
    if callsign == "" or callsign == "def" or type == "ZZZZ":
        # do nothing
        out = out + ""
    else:
        out = out + " CallsignPrefix=\"" + xml_attr(callsign) + "\""
    out = out + " TypeCode=\"" + xml_attr(type) + "\" ModelName=\"" + xml_attr(modeltitle) + "\" /> \n"
    return out

# Escapes a value for an XML attribute, so that a title with "&" or a quote still gives a valid VMR.
def xml_attr(value):
    return value.replace("&", "&amp;").replace("\"", "&quot;").replace("<", "&lt;").replace(">", "&gt;")

# Ensures that callsign entries are 3-letter airline identifiers. Otherwise, leave this blank.
# For the IVAO MTL it returns None when the livery has no airline code a callsign can start with (see mtl_airline_code).
def determine_callsign_prefix(entry):
    global lib
    if lib == "aig":
        try:
            return entry["icao_airline"].strip().strip("\"").strip()
        except:
            return ""
    if lib == "ivao":
        return mtl_airline_code(entry.get("texture", ""), entry.get("ui_variation", ""), mtl_type_code(entry.get("ui_type", "")))

# The CallsignPrefix of an IVAO MTL livery. vPilot uses a rule when the callsign starts with its CallsignPrefix.
#   ""    no prefix: a type-only rule. Used for the plain model of a type (texture="default" or no texture),
#         so that every aircraft of that type without an airline rule of its own gets it, and for the type ZZZZ
#         (no type designator: the MTL has a blimp, a balloon and an invisible model for it).
#   "ABC" the ICAO airline code. It is taken from the catalog name in ui_variation ("Air Dolomiti (DLA)"), because
#         the texture names contain typos (texture="DAL" for Air Dolomiti, "EZE" for EasyJet). Liveries without a
#         code in their name fall back to the first three letters of the texture.
#   None  no usable code: ZZZ (no airline, a mix of private and government aircraft), "@xx" (military and
#         government), numbers or a texture shorter than three letters. No callsign starts with these, so the
#         rule would never match; the livery is left out of the VMR (-v prints each one).
AIRLINE_CODE = re.compile(r"[A-Z]{3}")
NO_AIRLINE = "ZZZ"

#   A few names have the airline code in an earlier bracket and a livery tag last ("Emirates (UAE) (NBA)"): when
#   the texture starts with one of the earlier codes, that one is the airline. Liveries named after the plain
#   model with the type as texture (texture="HAR" for "AV-8 Harrier" of type HAR) get a type-only rule as well.
#   The MTL also has an invisible model (texture="dummy", "No Model (Invisible)"). It is left out as well: in the
#   type-only ZZZZ rule vPilot would pick it at random and show some aircraft as nothing at all.
#   The plain model is not always called "default": the MTL also names its textures "white" or "blank"
#   (texture="white" for "Cessna Caravan", texture="BLANK" for "General Aviation (Blank)"), and some plain models
#   have the texture ZZZ with a generic catalog name ("Default", "White", "White (Blank)", "General Aviation").
#   All of these are the plain model of their type and get the type-only rule; without it, "white" and "blank"
#   would become the callsigns WHI and BLA (Blue Air!), and the ZZZ ones would be left out, so an SR22 without an
#   airline rule would show nothing although the MTL has a default SR22.
#   A white livery named after the aircraft ("Hawker 800 (White)", "Learjet 35 (White)", "Citation Longitude
#   (White)") or after the manufacturer's house colours ("House Colors") with no airline code is the plain model too.
INVISIBLE_TEXTURE = "dummy"
PLAIN_TEXTURES = ("", "default", "white", "blank")
PLAIN_NAMES = ("default", "white", "blank", "general aviation", "house colors", "house colours", "house livery")
PLAIN_QUALIFIERS = ("white", "blank")

def is_plain_model_name(ui_variation):
    """True for a catalog name that only says the livery is the plain model: "Default", "White (Blank)",
    "General Aviation (Blank)", "House Colors", or any aircraft name with only "(White)" / "(Blank)" after it
    ("Hawker 800 (White)"). A name with an airline code or a registration is never one."""
    base, qualifiers, code = livery_name_parts(ui_variation)
    if code != "" or not all(q.strip().lower() in PLAIN_QUALIFIERS for q in qualifiers):
        return False
    return base.lower() in PLAIN_NAMES or len(qualifiers) > 0

def mtl_airline_code(texture_name, ui_variation, type_code=""):
    texture = texture_name.strip().strip("\"")
    if texture.lower() == INVISIBLE_TEXTURE:
        return None
    if texture.lower() in PLAIN_TEXTURES or type_code == "ZZZZ" or is_plain_model_name(ui_variation):
        return ""
    base, qualifiers, code = livery_name_parts(ui_variation)
    prefix = texture[:3].upper()
    if code != prefix and prefix in qualifiers and AIRLINE_CODE.fullmatch(prefix) and prefix != NO_AIRLINE:
        code = prefix
    if not AIRLINE_CODE.fullmatch(code) or code == NO_AIRLINE:
        if type_code and texture.upper() == type_code:
            return ""
        code = prefix
    if not AIRLINE_CODE.fullmatch(code) or code == NO_AIRLINE:
        return None
    return code

# The aircraft type of an IVAO MTL livery: the first four characters of ui_type ("A320", "B38M", "F14").
def mtl_type_code(ui_type):
    return ui_type.strip().strip("\"")[:4].strip().upper()

# The fallback model of an aircraft type that has no plain model.
#
# vPilot looks for a rule in four passes: callsign prefix and type, prefix and a similar type, type only,
# similar type only. Without a type-only rule, an aircraft whose airline has no livery of that type in the
# MTL (a KLM A350 when the MTL has no KLM A350) ends up as vPilot's default aircraft, although the MTL has the
# type. The plain model of a type gives it a type-only rule (see mtl_airline_code), but most types have no
# plain model. For those, the type-only rule gets the next best thing, in this order:
#   1. the manufacturer's house livery, which is as good as a white model: "Airbus Industries (AIB)",
#      "Boeing Commercial Group (BOE)", "House Livery (ATR)". These liveries keep their own airline rule too.
#   2. otherwise, the liveries of the type that have no usable airline code and are therefore in no other
#      rule (ZZZ private and government aircraft, "@xx" military). The right type in someone else's colours
#      is still closer than a different aircraft. When the type has civil ones (no "@" in the MTL id), the
#      military ones are left out of it: a NetJets or private Gulfstream III should look like the private
#      "Gulfstream G-III" (GLF3ZZZ), not two times out of three like a US Air Force C-20 (GLF3@UL, GLF3@UL2).
#      The same goes for the Piaggio P180 (one private livery, eight Italian military and police ones) and
#      the PC-12. A type with only military liveries (F-14) still gets them all.
# A type with neither is left to vPilot's default aircraft. An airline's own liveries are never used as the
# fallback for other airlines. The invisible model is never a fallback.
# The type-only rule is only used when no rule with the callsign prefix fits, so it cannot take over a rule
# of an airline, a preset or the user's own rules.
MANUFACTURER_CODES = ("AIB", "BOE", "EMB", "BBA", "ATR", "EVX", "ADB", "ILF", "BAE", "ECF")
# The MTL ids (and textures) of military and government liveries have an "@" with the country: GLF3@UL, P180@IT.
MILITARY_MARK = "@"

def type_fallbacks(liveries):
    """The fallback liveries per type: {type: [MTL ids]} for every type without a plain model. liveries is an
    iterable of (MTL id, airline code as mtl_airline_code gives it, type), in the order of the MTL."""
    plain = set()
    house = defaultdict(list)
    no_code = defaultdict(list)
    for title, airline, type in liveries:
        if airline == "":
            plain.add(type)
        elif airline is None:
            no_code[type].append(title)
        elif airline in MANUFACTURER_CODES:
            house[type].append(title)
    fallbacks = {}
    for type in list(house) + list(no_code):
        if type in plain or type in fallbacks:
            continue
        if type in house:
            fallbacks[type] = house[type]
        else:
            civil = [title for title in no_code[type] if MILITARY_MARK not in title]
            fallbacks[type] = civil if len(civil) > 0 else no_code[type]
    return fallbacks

def add_type_fallbacks(model_list, liveries):
    """Adds the type-only rule of each type without a plain model to model_list (see type_fallbacks) and
    returns what was added. model_list is model_list[airline][type] = [MTL ids], as create_model_list builds it.
    The invisible model must not be in liveries."""
    fallbacks = type_fallbacks(liveries)
    type_only = model_list.setdefault("", {})
    for type, titles in fallbacks.items():
        if type not in type_only:
            type_only[type] = list(titles)
    return fallbacks

# Groups the liveries into rules: one rule per airline and aircraft type with all its liveries as alternatives.
# model_list[airline][type] is the list of liveries (MTL ids) in the order they were found; special is the set of
# special liveries (see is_standard_livery). With standard_only the special liveries are left out, unless an
# airline has nothing but special liveries for a type: a special livery is still a better match than a generic one.
# Returns a list of (airline, type, liveries, kept) where kept is True when special liveries were kept for that reason.
# vmr_gui.py uses the same function, so the GUI and the script always generate the same rules.
def group_rules(model_list, special, standard_only):
    rules = []
    for airline in model_list:
        for type in model_list[airline]:
            variants = model_list[airline][type]
            kept = False
            if standard_only:
                standard_variants = [v for v in variants if v not in special]
                if len(standard_variants) > 0:
                    variants = standard_variants
                else:
                    kept = True
            rules.append((airline, type, variants, kept))
    return rules

# Decides whether a livery is the standard airline livery or a special / alternative one.
#
# The IVAO MTL puts the livery name from the MTL catalog into ui_variation, in the form
#   ui_variation="Air Canada (ACA)"                  -> the standard livery
#   ui_variation="Air Canada (old colors) (ACA)"     -> an alternative livery
#   ui_variation="Lufthansa (Star Alliance) (DLH)"   -> an alternative livery
# The last group in brackets is the airline code; every group before it describes what is special about the livery.
# A livery without such a group is the standard livery. A few descriptions do not make a livery special: they only
# say which engines or winglets the model has, that it is the airline's new scheme, or that the livery is the white
# one ("Hawker 800 (White)", "General Aviation (Blank)": the plain model is the standard of its type). Those are
# listed below.
#
# If there is no ui_variation (older packages), the texture name decides instead: in the catalog the standard
# livery has no number (A320EWG = Eurowings, A320EWG2 = Eurowings Europa Park), and the texture name in the
# aircraft.cfg follows the same convention (texture="EWG" vs texture="EWG2").
NEUTRAL_QUALIFIERS = re.compile(
    r"^(cfm|iae|pw|p&w|pratt ?& ?whitney|rr|rolls[ -]?royce|ge|trent|leap|neo|ceo)( engines?)?$"
    r"|^(nc|new( colou?rs| livery| scheme)?|current( colou?rs| livery)?)$"
    r"|^(wl|(blended |split |scimitar )?winglets|sharklets)$"
    r"|^(white|blank)$"
)

def livery_name_parts(ui_variation):
    name = ui_variation.strip().strip("\"")
    groups = re.findall(r"\(([^()]*)\)", name)
    base = re.sub(r"\s*\([^()]*\)", "", name).strip()
    airline = ""
    if len(groups) > 0 and re.fullmatch(r"[A-Z0-9]{3}", groups[-1].strip()):
        airline = groups.pop().strip()
    return base, [g.strip() for g in groups], airline

def is_standard_livery(texture_name, ui_variation):
    if ui_variation.strip().strip("\"") != "":
        base, qualifiers, airline = livery_name_parts(ui_variation)
        return all(NEUTRAL_QUALIFIERS.match(q.lower()) for q in qualifiers)
    name = texture_name.strip().strip("\"")
    return re.search(r"[0-9]", name) is None

# Depending on if we are creating a VMR from the IVAO MTL or the AIG models, the aircraft type is located at a different part of the aircraft.cfg.
def determine_aircraft_type(config, section):
    global lib
    if lib == "aig":
        for mSection in config.sections():
            try:
                if "general" in mSection:
                    return config["general"]["icao_type_designator"][1:-1]
                elif "General" in mSection:
                    return config["General"]["icao_type_designator"][1:-1]
                elif "GENERAL" in mSection:
                    return config["GENERAL"]["icao_type_designator"][1:-1]
            except:
                return ""
        return ""
    else:
        return mtl_type_code(config[section]["ui_type"])
    

# Some IVAO MTL aircraft.cfg files ship with a broken section header "VERSION]" (missing the opening "[").
# configparser refuses to parse such a file, so the whole model would be left out of the VMR.
# This function fixes only that one problem: lines that read "VERSION]" are rewritten as "[VERSION]".
# The file is handled as raw bytes so the encoding, line endings and every other line stay exactly as they were.
# Returns True if the file was changed.
BROKEN_VERSION_LINE = re.compile(rb"^([ \t]*)VERSION\](?=[ \t]*(\r\n|\r|\n|$))")

def fix_version_section(file_to_read):
    try:
        with open(file_to_read, "rb") as f:
            lines = f.read().splitlines(keepends=True)
    except OSError:
        return False

    changed = False
    for i, line in enumerate(lines):
        new_line, count = BROKEN_VERSION_LINE.subn(rb"\1[VERSION]", line, count=1)
        if count:
            lines[i] = new_line
            changed = True
            if verbose: print("  Fixed 'VERSION]' -> '[VERSION]' on line " + str(i + 1) + " of " + file_to_read)

    if changed:
        try:
            with open(file_to_read, "wb") as f:
                f.writelines(lines)
            fixed_files.append(file_to_read)
        except OSError as err:
            print("Could not write fix to " + file_to_read + ": " + str(err))
            return False
    return changed

# Ground handling.
#
# Some MTL models have the ground handling of a parked aircraft built into the model: stairs, a fuel truck, a
# catering truck, a tug, belt loaders, baggage carts, chocks and cones (IVAO_A20N_CFML, IVAO_A333_PW, IVAO_A346,
# IVAO_A359, IVAO_B738, IVAO_B753_AIG and others). They all hang under one top-level node of model.gltf,
# "groundservice" ("groundservice.002" in the A346 and the B753, plus "groundservice_front" in the A359), which
# model.xml shows when the engines are off and the aircraft stands still. The A332 and A333 with GE engines only
# have chocks and cones ("chocksandcones"), the Rafale a ladder ("ladder").
# --remove-ground-handling takes these nodes out of the scene of the model, so the simulator never draws them.
# Only the list of top-level nodes ("scenes") in model.gltf is rewritten: the nodes themselves, model.bin and every
# other byte of the file stay as they are, and the interactive points in flight_model.cfg (where the simulator's
# own fuel truck and ground power unit connect) are not touched. Nothing under such a node is part of the aircraft,
# because the node is hidden whenever the engines run. (In the B738 and the A333 the PILOT_0 and PILOT_1 nodes are
# the drivers of the fuel and catering trucks; they go with the trucks.)
# The simulator reads the size and date of every file of the package from layout.json, so the entries of the
# changed files are updated there.
#
# Before a file is changed, it is copied into ground_handling_backup in the MTL folder (layout.json too), and
# backup.json there remembers what the script wrote. --restore-ground-handling puts the backups back, but only where
# the file is still the one the script wrote: when the MTL Installer has replaced a model in the meantime, the new
# file is kept and the old backup is thrown away. When nothing is left to put back, the backup folder is removed.
# A run with neither option doesn't touch the models.
#
# vmr_gui.py has the same two actions as buttons. It calls the functions below with the MTL folder it uses, and
# each call returns its own report, so the script and the GUI always change the models the same way.
GROUND_HANDLING_NODE = re.compile(r"^(groundservice|groundservice_front|chocksandcones|ladder)(\.\d+)?$")
# A model.gltf without one of these words has no ground handling, and is not read as JSON at all.
GROUND_HANDLING_WORDS = (b"groundservice", b"chocksandcones", b"ladder")
GROUND_HANDLING_BACKUP = "ground_handling_backup"
BACKUP_LIST = "backup.json"
UTF8_BOM = b"\xef\xbb\xbf"
# layout.json keeps the time a file was last written as a Windows file time: 100 ns steps since 1601.
FILETIME_1970 = 116444736000000000

# The report of the last run of the script (see ground_handling_report).
ground_handling_result = None

def ground_handling_report():
    """What one removal or restore did. Paths are relative to the MTL folder, with "/"."""
    return {
        "removed": [],    # (path, [names of the nodes taken out])
        "already": 0,     # model files the ground handling was already taken out of in an earlier run
        "restored": [],   # paths
        "dropped": [],    # paths whose backup was thrown away because the MTL Installer has replaced the file since
        "failed": [],     # (path, reason)
    }

def json_member_span(text, key):
    """The start and end of the value of the top-level member key of the JSON object in text, or None.
    Used to rewrite one member without writing the rest of the file again."""
    decoder = json.JSONDecoder()
    space = re.compile(r"\s*")
    i = space.match(text, 0).end()
    if text[i:i + 1] != "{":
        return None
    i = space.match(text, i + 1).end()
    while i < len(text) and text[i] != "}":
        name, i = decoder.raw_decode(text, i)
        i = space.match(text, i).end() + 1  # the ":"
        start = space.match(text, i).end()
        value, end = decoder.raw_decode(text, start)
        if name == key:
            return start, end
        i = space.match(text, end).end()
        if text[i:i + 1] == ",":
            i = space.match(text, i + 1).end()
    return None

def detach_ground_handling(text):
    """Takes the ground handling nodes (GROUND_HANDLING_NODE) out of the scenes of the model.gltf in text.
    Returns (new text, [names of the nodes taken out]); the text is returned unchanged when there are none.
    Only the "scenes" member is written again, because the json module would change how the numbers in the
    rest of the file are written (0.16666666666666667 becomes 0.16666666666666666)."""
    gltf = json.loads(text)
    if not isinstance(gltf, dict) or not isinstance(gltf.get("nodes"), list) or not isinstance(gltf.get("scenes"), list):
        return text, []
    nodes = gltf["nodes"]
    def is_ground_handling(index):
        return (type(index) is int and 0 <= index < len(nodes) and isinstance(nodes[index], dict)
                and GROUND_HANDLING_NODE.match(str(nodes[index].get("name", ""))) is not None)
    removed = []
    for scene in gltf["scenes"]:
        if isinstance(scene, dict) and isinstance(scene.get("nodes"), list):
            removed += [nodes[index]["name"] for index in scene["nodes"] if is_ground_handling(index)]
            scene["nodes"] = [index for index in scene["nodes"] if not is_ground_handling(index)]
    if len(removed) == 0:
        return text, []
    start, end = json_member_span(text, "scenes")
    return text[:start] + json.dumps(gltf["scenes"], separators=(",", ":"), ensure_ascii=False) + text[end:], removed

def sha256(data):
    return hashlib.sha256(data).hexdigest()

def model_files(airplanes):
    """The model.gltf files of the models in airplanes (the MTL's SimObjects/Airplanes), in a fixed order."""
    return sorted(Path(airplanes).resolve().glob("*/model*/*.gltf"))

def read_backup_list(backup, report):
    """The files in the backup: {path in the package: {"original", "changed": SHA-256, "layout": the
    original layout.json entry or None, "nodes": [...]}}. None when backup.json exists but can't be read, so
    that the backups are never overwritten or thrown away because of a damaged list."""
    path = backup / BACKUP_LIST
    if not path.exists():
        return {}
    try:
        files = json.loads(path.read_text(encoding="utf-8")).get("files")
        if isinstance(files, dict) and all(isinstance(entry, dict) for entry in files.values()):
            return files
    except (OSError, ValueError, AttributeError):
        pass
    report["failed"].append((str(path), "the list of backups can't be read, so the ground handling was neither removed nor put back"))
    return None

def write_backup_list(backup, files):
    backup.mkdir(parents=True, exist_ok=True)
    (backup / BACKUP_LIST).write_text(json.dumps({"files": files}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

def read_layout(package, report):
    """(bytes, data, {lower-case path: entry}) of layout.json, or None when there is none or it can't be read."""
    path = package / "layout.json"
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8-sig"))
        entries = {str(entry.get("path", "")).replace("\\", "/").lower(): entry
                   for entry in data.get("content", []) if isinstance(entry, dict)}
        return raw, data, entries
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError) as err:
        report["failed"].append((str(path), "can't be read (" + str(err) + "), so the sizes of the changed files are not updated there"))
        return None

def write_layout(package, layout, report):
    raw, data, entries = layout
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if b"\r\n" in raw:
        text = text.replace("\n", "\r\n")
    try:
        (package / "layout.json").write_bytes((UTF8_BOM if raw.startswith(UTF8_BOM) else b"") + text.encode("utf-8"))
    except OSError as err:
        report["failed"].append((str(package / "layout.json"), "could not be written: " + str(err)))

def make_writable(path):
    if path.exists():
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)

def file_layout_entry(path):
    info = path.stat()
    return {"size": info.st_size, "date": info.st_mtime_ns // 100 + FILETIME_1970}

def remove_ground_handling_from(airplanes, report=None):
    """Takes the ground handling out of every model in airplanes (the MTL's SimObjects/Airplanes) that has it,
    with a backup first. Returns the report (see ground_handling_report)."""
    report = report if report is not None else ground_handling_report()
    package = Path(airplanes).resolve().parent.parent
    backup = package / GROUND_HANDLING_BACKUP
    files = read_backup_list(backup, report)
    if files is None:
        return report
    layout = read_layout(package, report)
    changed = []
    for path in model_files(airplanes):
        name = path.relative_to(package).as_posix()
        try:
            raw = path.read_bytes()
            if not any(word in raw for word in GROUND_HANDLING_WORDS):
                continue
            text, removed = detach_ground_handling(raw.decode("utf-8-sig"))
            if len(removed) == 0:
                if name in files and files[name].get("changed") == sha256(raw):
                    report["already"] += 1
                continue
            data = (UTF8_BOM if raw.startswith(UTF8_BOM) else b"") + text.encode("utf-8")
        except (OSError, ValueError, UnicodeDecodeError) as err:
            report["failed"].append((name, str(err)))
            continue
        # The backup comes first, so that a file is never changed without one. A file the MTL Installer has
        # replaced since an earlier run gets a new backup in place of the old one.
        copy = backup / name
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            make_writable(copy)
            shutil.copy2(path, copy)
            make_writable(copy)  # copy2 also copies "read-only", and the backup must be deletable later
            original_entry = layout[2].get(name.lower()) if layout else None
            files[name] = {"original": sha256(raw), "changed": sha256(data), "nodes": removed,
                           "layout": {key: original_entry.get(key) for key in ("size", "date")} if original_entry else None}
            write_backup_list(backup, files)
            path.write_bytes(data)
        except OSError as err:
            report["failed"].append((name, str(err)))
            # The file was not changed: forget its backup, so that a later restore doesn't think the Installer
            # replaced it. (An older backup of the same file is no use either: the file has its ground handling again.)
            try:
                files.pop(name, None)
                if copy.exists():
                    copy.unlink()
                write_backup_list(backup, files)
            except OSError:
                pass
            continue
        changed.append(path)
        report["removed"].append((name, removed))
        if verbose: print("  Ground handling removed from " + name + ": " + ", ".join(removed))
    if len(changed) > 0 and layout:
        try:
            if not (backup / "layout.json").exists():
                shutil.copy2(package / "layout.json", backup / "layout.json")
                make_writable(backup / "layout.json")
            for path in changed:
                entry = layout[2].get(path.relative_to(package).as_posix().lower())
                if entry is not None:
                    entry.update(file_layout_entry(path))
            write_layout(package, layout, report)
        except OSError as err:
            report["failed"].append((str(package / "layout.json"), str(err)))
    return report

def restore_ground_handling_to(airplanes, report=None):
    """Puts back the backups of the files that are still the ones a removal wrote, and throws away the backups
    of files that were replaced since. Returns the report (see ground_handling_report)."""
    report = report if report is not None else ground_handling_report()
    package = Path(airplanes).resolve().parent.parent
    backup = package / GROUND_HANDLING_BACKUP
    if not backup.is_dir():
        return report
    files = read_backup_list(backup, report)
    if files is None:
        return report
    layout = read_layout(package, report)
    restored = []
    for name, entry in sorted(files.items()):
        path = package / name
        copy = backup / name
        try:
            if not path.is_file() or sha256(path.read_bytes()) != entry.get("changed"):
                # The MTL Installer has replaced (or removed) the file since: it has its ground handling again.
                # If layout.json still has the size this script wrote, it gets the size of the new file.
                report["dropped"].append(name)
                if path.is_file():
                    restored.append((path, None))
            elif not copy.is_file() or sha256(copy.read_bytes()) != entry.get("original"):
                # Keep the entry, so that this is reported again: the model stays without its ground handling
                # until the MTL Installer replaces it.
                report["failed"].append((name, "the backup " + str(copy) + " is missing or damaged, so the file was left as it is"))
                continue
            else:
                shutil.copy2(copy, path)
                restored.append((path, entry.get("layout")))
                report["restored"].append(name)
                if verbose: print("  Ground handling put back into " + name)
            del files[name]
            if copy.exists():
                copy.unlink()
        except OSError as err:
            report["failed"].append((name, str(err)))
    if len(restored) > 0 and layout:
        layout_changed = False
        for path, original_entry in restored:
            entry = layout[2].get(path.relative_to(package).as_posix().lower())
            if entry is None:
                continue
            if original_entry:
                entry.update(original_entry)
                layout_changed = True
            elif entry.get("size") != path.stat().st_size:
                entry.update(file_layout_entry(path))
                layout_changed = True
        if layout_changed:
            write_layout(package, layout, report)
    try:
        if len(files) == 0:
            shutil.rmtree(backup)
        else:
            write_backup_list(backup, files)
    except OSError as err:
        report["failed"].append((str(backup), str(err)))
    return report

def ground_handling_status(airplanes):
    """How the models in airplanes stand: {"present": paths of the model files that still have ground handling,
    "removed": paths of those it was taken out of (still the files the removal wrote), "damaged": paths of model
    files that can't be read}. Changes nothing."""
    package = Path(airplanes).resolve().parent.parent
    report = ground_handling_report()
    files = read_backup_list(package / GROUND_HANDLING_BACKUP, report) or {}
    status = {"present": [], "removed": [], "damaged": []}
    for path in model_files(airplanes):
        name = path.relative_to(package).as_posix()
        try:
            raw = path.read_bytes()
            if name in files and files[name].get("changed") == sha256(raw):
                status["removed"].append(name)
            elif any(word in raw for word in GROUND_HANDLING_WORDS) and detach_ground_handling(raw.decode("utf-8-sig"))[1]:
                status["present"].append(name)
        except (OSError, ValueError, UnicodeDecodeError):
            status["damaged"].append(name)
    return status

def print_ground_handling(report, airplanes, removing):
    backup = Path(airplanes).resolve().parent.parent / GROUND_HANDLING_BACKUP
    if len(report["removed"]) > 0:
        print("\n\nThe ground handling (stairs, trucks, tug, baggage carts, chocks) was removed from " + str(len(report["removed"])) + " model files:")
        for name, nodes in report["removed"]:
            print(name)
        print("You see the change the next time you start the simulator. The original files are in " + str(backup) + ".")
        print("An update with the IVAO MTL Installer can bring the ground handling back: then run the script with --remove-ground-handling again.")
        print("To put the ground handling back, run the script with --restore-ground-handling.")
    elif removing:
        if report["already"] > 0:
            print("\n\nThe ground handling is already removed from all " + str(report["already"]) + " model files that have it.")
        elif len(report["failed"]) == 0:
            print("\n\nNo model of this MTL has ground handling built in, so nothing was changed.")
    if len(report["restored"]) > 0:
        print("\n\nThe ground handling was put back into " + str(len(report["restored"])) + " model files (you see it the next time you start the simulator):")
        for name in report["restored"]:
            print(name)
        print("To remove it again, run the script with --remove-ground-handling.")
    elif not removing and len(report["dropped"]) == 0 and len(report["failed"]) == 0:
        print("\n\nThere is no ground handling to put back: it was never removed, or it is back already.")
    if len(report["dropped"]) > 0:
        print("\n\nThe IVAO MTL Installer has replaced these model files since the ground handling was removed, so they have it again and their old backups were deleted:")
        for name in report["dropped"]:
            print(name)
    if len(report["failed"]) > 0:
        print("\n\nThe ground handling could not be changed in these files:")
        for name, reason in report["failed"]:
            print(name + ": " + reason)

# Reads all the aircraft.cfg files from the directory models_directory.
# Assemble all the aircraft.cfg entries into a dictionary with format: model_list[CallsignPrefix][TypeCode][ModelName]
def create_model_list():
    model_list = defaultdict(dict)
    titles_seen = set()

    # sorted, so that the liveries of a rule are always in the same order (vmr_gui.py sorts the same way)
    for model in sorted(os.listdir(models_directory)):
        global model_list_len
        model_list_len = model_list_len + 1
        file_to_read = models_directory + "/" + model + "/aircraft.cfg"
        # strict=False: some MTL aircraft.cfg files contain a section or option twice (for example a second
        # [VERSION] section at the end of the file). The default strict parser would refuse the whole file.
        config = configparser.ConfigParser(strict=False)
        try:
            if verbose: print("Reading " + file_to_read + "...")
            fix_version_section(file_to_read)
            # MTL files are UTF-8 (sometimes with a BOM); a few older ones use a Windows code page instead.
            # Try UTF-8 first and fall back to cp1252, independent of the locale the script runs under.
            try:
                config.read(file_to_read, encoding="utf-8-sig")
            except UnicodeDecodeError:
                config = configparser.ConfigParser(strict=False)
                config.read(file_to_read, encoding="cp1252")
        except configparser.Error as err:
            print(err)
            errored_files.append(file_to_read)
            pass
        except UnicodeDecodeError as err:
            print("Could not decode " + file_to_read + ": " + str(err))
            errored_files.append(file_to_read)
            pass
        for section in config.sections():
            # [fltsim.0] in the MTL, [FLTSIM.0] in other libraries
            if "fltsim" in section.lower():
                global texture_len
                texture_len = texture_len + 1
                try:
                    acf_type = determine_aircraft_type(config, section)
                except Exception as err:
                    print(file_to_read + " [" + section + "] has no readable aircraft type (" + str(err) + "), skipping.")
                    errored_files.append(file_to_read)
                    continue

                # TypeCode cannot be blank.
                if acf_type == "":
                    print(file_to_read + " [" + section + "] has an empty aircraft type, skipping.")
                    errored_files.append(file_to_read)
                    continue

                try:
                    # title="A320AAF" or title=A320AAF: the ModelName is the title without the quotes
                    texture_title = config[section]["title"].strip().strip("\"").strip()
                    if texture_title == "":
                        raise ValueError("empty title")
                    callsign_prefix = determine_callsign_prefix(config[section])
                    texture_name = config[section].get("texture", "")
                    ui_variation = config[section].get("ui_variation", "")
                except Exception as err:
                    print(file_to_read + " [" + section + "] could not be read (" + str(err) + "), skipping.")
                    errored_files.append(file_to_read)
                    continue
                # Two liveries with the same title cannot be told apart by vPilot; the first one found is used.
                if texture_title in titles_seen:
                    print(file_to_read + " [" + section + "]: the title " + texture_title + " is already used by another livery, skipping.")
                    errored_files.append(file_to_read)
                    continue
                titles_seen.add(texture_title)
                if lib == "ivao":
                    standard = is_standard_livery(texture_name, ui_variation)
                    livery_info[texture_title] = (callsign_prefix, acf_type, texture_name.strip("\""), ui_variation.strip("\""), standard)
                    if not standard:
                        special_titles.add(texture_title)
                        if verbose: print("  Special livery: " + texture_title + " (" + ui_variation.strip("\"") + ")")
                    if callsign_prefix is None:
                        continue
                try:
                    model_list[callsign_prefix][acf_type].append(texture_title)
                except:
                    model_list[callsign_prefix][acf_type] = [texture_title]

    if lib == "ivao":
        add_fallback_rules(model_list)
    return model_list

# Gives every type without a plain model its type-only fallback rule (see type_fallbacks) and counts the
# liveries that are still left out of the VMR.
def add_fallback_rules(model_list):
    global fallback_rules, no_code_len
    # the invisible model is never a fallback
    liveries = [(title, info[0], info[1]) for title, info in livery_info.items() if info[2].lower() != INVISIBLE_TEXTURE]
    fallback_rules = add_type_fallbacks(model_list, liveries)
    in_fallback = {title for titles in fallback_rules.values() for title in titles}
    for title, info in livery_info.items():
        if info[0] is None and title not in in_fallback:
            no_code_len = no_code_len + 1
            if verbose: print("  No airline code, left out: " + title + " (" + info[3] + ")")
    if verbose:
        for type in fallback_rules:
            print("  Fallback for type " + type + " (no plain model): " + "//".join(fallback_rules[type]))

# Goes through the models_list and writes the rules to the output file.
# Some airlines have multiple available textures for a single type. These are combined into one entry and the ModelNames are separated with "//"
# With standard_only, the special liveries are left out (see is_standard_livery).
def write_rules(model_list, output, standard_only):
    global airlines_len, special_skipped, special_kept, rules_len
    if not standard_only: airlines_len = airlines_len + len(model_list)

    for airline, type, variants, kept in group_rules(model_list, special_titles, standard_only):
        if standard_only:
            if kept:
                special_kept += len(variants)
            else:
                special_skipped += len(model_list[airline][type]) - len(variants)

        if(type.endswith("\"")):
            type = type[:-1]
        output.write(build_rule(airline, type, "//".join(variants)))
        if verbose and not standard_only: print("Created rule for airline " + airline + " type " + type)
        if not standard_only: rules_len = rules_len + 1

# Writes one VMR file.
def write_vmr(model_list, path, standard_only):
    output = open(path, "w", encoding="utf-8")
    output.write("<?xml version=\"1.0\" encoding=\"utf-8\"?> \n")
    output.write("<ModelMatchRuleSet> \n")
    write_rules(model_list, output, standard_only)
    output.write("</ModelMatchRuleSet> \n")
    output.write("<!-- VMR created by create-ivao-vmr https://github.com/andrewward2001/create-ivao-vmr -->")
    output.close()

def main():
    print("Building VMR for library: " + lib)
    print("Reading models from: " + os.path.abspath(models_directory))
    if not os.path.isdir(models_directory):
        print("ERROR: the directory " + models_directory + " does not exist.")
        print("Run this script from the root folder of the MTL library (the folder that contains \"SimObjects\"), or pass the path with -d.")
        return

    # Collect the rules first, so that a crash while reading the models never leaves a half-written VMR behind.
    model_list = create_model_list()

    output_directory.mkdir(parents=True, exist_ok=True)
    write_vmr(model_list, output_directory / output_file, False)
    if lib == "ivao":
        stem = Path(output_file).stem
        standard_file = stem + "_standard" + Path(output_file).suffix
        write_vmr(model_list, output_directory / standard_file, True)
    print("\n\nDone!")
    print("Processed: " + str(model_list_len) + " models.")
    print("Processed: " + str(texture_len) + " textures.")
    print("Processed: " + str(airlines_len) + " airlines.")
    print("Processed: " + str(rules_len) + " rules.")
    print("VMR created: " + os.path.abspath(output_directory / output_file))
    if lib == "ivao":
        print("Standard liveries only VMR created: " + os.path.abspath(output_directory / standard_file))
        print("  Special liveries left out: " + str(special_skipped) + ".")
        if special_kept > 0:
            print("  Special liveries kept because the airline has no standard livery for that aircraft type: " + str(special_kept) + ".")
        if len(fallback_rules) > 0:
            house = sum(1 for titles in fallback_rules.values() if livery_info[titles[0]][0] in MANUFACTURER_CODES)
            print("Type-only fallback rules for aircraft types without a plain model: " + str(len(fallback_rules)) + " (" + str(house) + " with the manufacturer's house livery, " + str(len(fallback_rules) - house) + " with liveries that have no airline code). Run the script with -v to see them.")
        if no_code_len > 0:
            print("Liveries left out of both VMRs because they have no airline code a callsign can start with (ZZZ, military \"@\" codes) and their type has a plain model (or, for military ones, a private livery as its fallback), or because they are the invisible model: " + str(no_code_len) + ". Run the script with -v to see them.")
    if(len(fixed_files) != 0):
        print("\n\nSome aircraft.cfg files had a broken \"VERSION]\" section header. It was fixed to \"[VERSION]\" so the file could be read:")
        for file in fixed_files:
            print(file)
    if(len(errored_files) != 0):
        print("\n\nSome files had errors and were not included in the VMR:")
        for file in sorted(set(errored_files)):
            print(file)
        print("Usually this is because of an error where the file says [VERSION]. See GitHub for more details.")
        print("The VMR was still created but aircraft of this type will not show up unless the problem is fixed and the script is run again.")
    # The ground handling comes after the VMRs, so that a problem with a model file never stops the VMR.
    global ground_handling_result
    if remove_ground_handling and restore_ground_handling:
        print("\n\n--remove-ground-handling and --restore-ground-handling can't be used together, so the models were not changed.")
    elif (remove_ground_handling or restore_ground_handling) and lib != "ivao":
        print("\n\n--remove-ground-handling and --restore-ground-handling work with the IVAO MTL only, so nothing was changed.")
    elif remove_ground_handling:
        ground_handling_result = remove_ground_handling_from(models_directory)
        print_ground_handling(ground_handling_result, models_directory, True)
    elif restore_ground_handling:
        ground_handling_result = restore_ground_handling_to(models_directory)
        print_ground_handling(ground_handling_result, models_directory, False)

if __name__ == "__main__":
    parse_command_line()
    try:
        main()
    except Exception:
        print("\n\nERROR: the script crashed. Details:")
        traceback.print_exc()
        print("The full output was saved to " + os.path.abspath(log_file) + ". Please attach it when reporting the problem on GitHub.")
    finally:
        if pause_at_end:
            try:
                input("\nPress Enter to close this window...")
            except EOFError:
                pass
