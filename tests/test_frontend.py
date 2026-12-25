# The front end in gui/: the page and the script fit together, and the pure functions of app.js behave like
# their Python counterparts (AGENTS.md, invariant 3). The JavaScript tests need Node.js and are skipped
# without it (GitHub's Windows runners have it).

import json
import re
import shutil
import subprocess
import unittest

from support import ROOT, vmr_gui

GUI = ROOT / "gui"
APP_JS = (GUI / "app.js").read_text(encoding="utf-8")
INDEX = (GUI / "index.html").read_text(encoding="utf-8")
NODE = shutil.which("node")
# Created by app.js itself (datalists for the inputs)
DYNAMIC_IDS = {"airlines", "types", "models"}


def js_function(name):
    """The source of a top-level function of the app.js IIFE (indented by two spaces)."""
    match = re.search(r"^  function %s\(.*?^  }$" % name, APP_JS, re.S | re.M)
    if not match:
        raise AssertionError("function %s not found in app.js" % name)
    return match.group(0)


def run_js(functions, expression, data):
    """Evaluates expression with the given app.js functions defined and `data` bound; returns the JSON result."""
    script = "\n".join(js_function(f) for f in functions) + \
        "\nconst data = JSON.parse(require('fs').readFileSync(0, 'utf8'));\nprocess.stdout.write(JSON.stringify(%s));" % expression
    result = subprocess.run([NODE, "-e", script], input=json.dumps(data), capture_output=True, text=True, encoding="utf-8", timeout=60)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


class PageTest(unittest.TestCase):
    def test_every_element_the_script_uses_exists(self):
        ids = set(re.findall(r'\bid="([^"]+)"', INDEX))
        used = set(re.findall(r'\$\("([^"]+)"\)', APP_JS))
        self.assertEqual(used - ids - DYNAMIC_IDS, set())

    def test_static_files_exist(self):
        for path in re.findall(r'(?:src|href)="/static/([^"]+)"', INDEX):
            self.assertTrue((GUI / path).is_file(), path)

    def test_no_external_resources(self):
        # the GUI has to work offline and without a CDN
        self.assertNotRegex(INDEX, r'(?:src|href)="https?://(?!mtl\.ivao\.aero)')

    def test_wizard_steps(self):
        # The page is a wizard: 1 basic rules (the MTL rules), 2 presets, 3 my rules with the liveries, 4 the output.
        steps = re.findall(r'<section class="step" id="step(\d)" data-step="(\d)"', INDEX)
        self.assertEqual(steps, [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4")])
        buttons = re.findall(r'id="stepButton(\d)" data-step="(\d)"', INDEX)
        self.assertEqual(buttons, steps)
        self.assertIn('id="back"', INDEX)
        self.assertIn('id="continue"', INDEX)
        # the first step is the only one shown before the script runs
        self.assertRegex(INDEX, r'id="step1" data-step="1">')
        self.assertRegex(INDEX, r'id="step2" data-step="2" hidden>')
        self.assertRegex(INDEX, r'id="step3" data-step="3" hidden>')
        self.assertRegex(INDEX, r'id="step4" data-step="4" hidden>')
        # each element sits in the step the user expects it in
        sections = re.split(r'<section class="step"', INDEX)[1:]
        self.assertEqual(len(sections), 4)
        for element in ("mtlEnabled", "mtlStandard", "mtlAll", "mtlFolder", "errors", "checkUpdates"):
            self.assertIn('id="%s"' % element, sections[0], element)
        self.assertIn('id="presets"', sections[1])
        for element in ("rulesBody", "addRule", "importFile", "search", "library"):
            self.assertIn('id="%s"' % element, sections[2], element)
        for element in ("outputSummary", "fileName", "download", "outputFolder", "saveResult", "vmrText"):
            self.assertIn('id="%s"' % element, sections[3], element)
        # the save button is the wizard's last button: bottom right, where Continue is on the other steps
        nav = re.search(r'<footer class="wizard-nav">(.*?)</footer>', INDEX, re.S).group(1)
        self.assertEqual(re.findall(r'id="(\w+)"', nav), ["back", "stepPosition", "continue", "save"])
        self.assertIn('<button type="button" id="save" hidden>', nav)
        render = js_function("renderSteps")
        self.assertIn('$("continue").hidden = state.step === STEPS;', render)
        self.assertIn('$("save").hidden = state.step !== STEPS;', render)
        self.assertIn("const STEPS = 4;", APP_JS)

    def test_loading_screen(self):
        # shown from the first byte of the page (its words are in the HTML) until /api/state has answered
        self.assertRegex(INDEX, r'<div id="loading" class="loading"[^>]*>')
        self.assertNotRegex(INDEX, r'<div id="loading"[^>]*hidden')
        for element in ("loadingTitle", "loadingText", "loadingBar"):
            self.assertIn('id="%s"' % element, INDEX, element)
        init = re.search(r"^  async function init\(.*?^  }$", APP_JS, re.S | re.M).group(0)
        self.assertRegex(init, r"const hideLoading = watchLoading\(\);\s+try \{\s+const data = await api\(\"/api/state\"\)")
        self.assertTrue(init.rstrip().endswith("hideLoading();\n  }"))  # also after an error, so that the error can be read

    def test_switching_steps_keeps_every_choice(self):
        # Back and Continue only show and hide the sections. The state of the page (ticked presets, the MTL choice,
        # my rules, the search) must not be touched, and no step is rendered again from scratch.
        show = js_function("showStep")
        self.assertRegex(show, r'\.hidden = i !== state\.step')
        self.assertEqual(re.findall(r"state\.(\w+)\s*=", show), ["step"])
        for render in ("renderPresets", "renderRules", "renderMtl", "renderLibrary", "applySettings", "applyMyRules"):
            self.assertNotIn(render, show, render)
        for element in ("back", "continue"):
            self.assertRegex(APP_JS, r'\$\("%s"\)\.addEventListener\("click", \(\) => showStep\(state\.step [-+] 1\)\)' % element)

    def test_api_paths_exist_on_the_server(self):
        server = (ROOT / "vmr_gui.py").read_text(encoding="utf-8")
        for path in set(re.findall(r'"(/api/[a-z\-./]+)', APP_JS)):
            self.assertIn('"%s' % path, server, path)


@unittest.skipUnless(NODE, "Node.js not installed")
class JavaScriptTest(unittest.TestCase):
    RULES = [
        {"callsign": "DLH", "exactCallsign": "DLH1", "flightNumbers": "1-9", "type": "A320", "models": ["A", "B&C", 'Q"<>']},
        {"callsign": "", "type": "C172", "models": ["C172"]},
        {"callsign": "AAA", "type": "", "models": ["X"]},
        {"callsign": "AAA", "type": "B738", "models": []},
    ]

    def test_syntax(self):
        result = subprocess.run([NODE, "--check", str(GUI / "app.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_build_vmr_is_the_same_as_python(self):
        for comment in ("Presets: a -- b; IVAO MTL: all liveries", ""):
            js = run_js(["buildVmr"], "buildVmr(data.rules, data.comment)", {"rules": self.RULES, "comment": comment})
            self.assertEqual(js, vmr_gui.build_vmr(self.RULES, comment or None))

    def test_normalise_rule(self):
        result = run_js(["normaliseRule"], "data.map(normaliseRule)", [
            {"callsign": " dlh ", "type": "a320 ", "models": [" A ", "", "B"]},
            {"exactCallsign": "okabc ", "flightNumbers": " 1-2 "},
        ])
        self.assertEqual(result, [
            {"callsign": "DLH", "type": "A320", "models": ["A", "B"]},
            {"callsign": "", "type": "", "models": [], "exactCallsign": "OKABC", "flightNumbers": "1-2"},
        ])

    def test_models_from_text(self):
        self.assertEqual(run_js(["modelsFromText"], "modelsFromText(data)", " A // B//// C "), ["A", "B", "C"])

    def test_rule_key_separates_conditions(self):
        keys = run_js(["ruleKey"], "data.map(ruleKey)", [
            {"callsign": "DLH", "type": "A320"},
            {"callsign": "DLH", "type": "A320", "exactCallsign": "DLH1"},
            {"callsign": "DLH", "type": "A320", "flightNumbers": "1-9"},
            {"callsign": "DLH", "type": "A321"},
            {"callsign": "DLH", "type": "A320"},
        ])
        self.assertEqual(len(set(keys)), 4)
        self.assertEqual(keys[0], keys[4])

    def test_without_shadowed_rules_keeps_the_first_rule_for_each_condition(self):
        rules = [
            {"callsign": "TVS", "type": "B738", "models": ["B738TVSWL"]},           # preset
            {"callsign": "SWR", "type": "BCS3", "models": ["BCS3SWR"]},             # preset, repeated by the MTL
            {"callsign": "SWR", "type": "BCS3", "exactCallsign": "SWR123", "models": ["BCS3SWR"]},
            {"callsign": "TVS", "type": "B738", "models": ["B738TVSWL2"]},          # MTL, shadowed by the preset
            {"callsign": "SWR", "type": "BCS3", "models": ["BCS3SWR"]},             # MTL, the same as the preset
            {"callsign": "", "type": "B738", "models": ["B738TVSWL2"]},
        ]
        result = run_js(["ruleKey", "withoutShadowedRules"], "withoutShadowedRules(data)", rules)
        self.assertEqual(result, [rules[0], rules[1], rules[2], rules[5]])

    def test_livery_dialog_is_on_the_page(self):
        # the livery of a preset rule opens over the page (a dialog), so the presets step does not need a second column
        self.assertIn('<dialog id="liveryDialog"', INDEX)
        self.assertNotIn("presetPreview", INDEX)
        self.assertNotIn("presetPreview", APP_JS)
        self.assertIn('$("liveryDialog")', js_function("showLiveryDialog"))

    def test_model_chip_opens_the_same_dialog(self):
        # a model already chosen in one of my rules opens in the same dialog as a livery of a preset (step 3 like step 2);
        # the ↗ in the chip still goes to the MTL catalog without opening the dialog
        chip = js_function("modelChip")
        self.assertIn("onclick: () => showLiveryDialog(mtlId)", chip)
        self.assertIn('catalogLink(mtlId, "↗")', chip)
        self.assertIn("e.stopPropagation()", chip)
        self.assertIn("showLiveryDialog(model)", js_function("presetCard"))

    def test_group_presets_makes_the_two_groups_of_the_tree(self):
        presets = [
            {"id": "airBaltic_ACMI", "category": "other"},
            {"id": "lufthansa_group", "category": "airlines"},
            {"id": "sas_group", "category": "airlines"},
            {"id": "old_preset"},  # no category: a preset from an older server answer counts as "other"
        ]
        groups = run_js(["groupPresets"], "groupPresets(data).map((g) => [g.category, g.title, g.presets.map((p) => p.id)])", presets)
        self.assertEqual(groups, [["airlines", "Airline groups", ["lufthansa_group", "sas_group"]],
                                  ["other", "Other presets", ["airBaltic_ACMI", "old_preset"]]])
        # a group without presets is left out
        only = run_js(["groupPresets"], "groupPresets(data).map((g) => g.category)", presets[1:3])
        self.assertEqual(only, ["airlines"])

    def test_group_selection(self):
        group = {"presets": [{"id": "a"}, {"id": "b"}]}
        for selected, expected in (([], "none"), (["a"], "some"), (["a", "b"], "all"), (["a", "b", "zzz"], "all")):
            result = run_js(["groupSelection"], "groupSelection(data.group, new Set(data.selected))", {"group": group, "selected": selected})
            self.assertEqual(result, expected, selected)

    def test_rule_conditions(self):
        self.assertEqual(run_js(["ruleConditions"], "data.map(ruleConditions)", [
            {"callsign": "", "type": "C172"}, {"callsign": "DLH", "exactCallsign": "DLH1", "flightNumbers": "1-9", "type": "A320"}]),
            ["* C172", "DLH =DLH1 #1-9 A320"])

    def test_update_info_text(self):
        # the line under "Check now" for every answer of /api/update
        statuses = [
            {"checked": False, "enabled": True, "current": "1.2.0"},
            {"checked": False, "enabled": False, "current": "1.2.0"},
            {"checked": True, "current": "dev", "latest": None, "development": True},
            {"checked": True, "current": "1.2.0", "latest": "1.2.0", "available": False},
            {"checked": True, "current": "1.2.0", "latest": "1.3.0", "available": True},
            {"checked": True, "current": "1.4.0", "latest": "1.3.0", "available": False, "development": True},
            {"checked": True, "current": "1.2.0", "error": "Could not check for a new version: offline"},
        ]
        self.assertEqual(run_js(["updateInfoText"], "data.map(updateInfoText)", statuses), [
            "", "The check at start is off.", "Version dev is a development version, so it is not checked for updates.",
            "You have the newest version (1.2.0).", "Version 1.3.0 is available.",
            "Version 1.4.0 is a development version, newer than the latest release (1.3.0).",
            "Could not check for a new version: offline"])

    def test_update_prompt_has_update_and_ignore(self):
        prompt = js_function("showUpdatePrompt")
        self.assertIn('"Update"', prompt)
        self.assertIn('"Ignore"', prompt)
        install = re.search(r"^  async function installUpdate\(.*?^  }$", APP_JS, re.S | re.M).group(0)
        self.assertNotIn("confirm(", install)  # "Update" installs right away, no second question
        self.assertIn('<dialog id="updateDialog"', INDEX)

    def test_step_summaries(self):
        # the line under each step button: what is chosen in that step
        summaries = run_js(["stepSummaries"], "data.map(stepSummaries)", [
            {"haveMtl": False, "mtlEnabled": True, "mtlMode": "all", "mtlCount": 0, "presets": [], "rules": 0, "total": 0, "fileName": "custom.vmr"},
            {"haveMtl": True, "mtlEnabled": False, "mtlMode": "all", "mtlCount": 0, "presets": ["smartwings group"], "rules": 1, "total": 1, "fileName": "mine.vmr"},
            {"haveMtl": True, "mtlEnabled": True, "mtlMode": "standard", "mtlCount": 1200, "presets": ["a", "b"], "rules": 2, "total": 1230, "fileName": ""},
            {"haveMtl": True, "mtlEnabled": True, "mtlMode": "all", "mtlCount": 1500, "presets": [], "rules": 0, "total": 1500, "fileName": "custom.vmr"},
        ])
        self.assertEqual(summaries, [
            ["no MTL found", "none ticked", "no rules yet", "nothing to save yet"],
            ["MTL rules not added", "smartwings group", "1 rule", "mine.vmr, 1 rule"],
            ["standard liveries (1200 rules)", "2 ticked: a, b", "2 rules", "custom.vmr, 1230 rules"],
            ["all liveries (1500 rules)", "none ticked", "no rules yet", "custom.vmr, 1500 rules"],
        ])

    def test_loading_text(self):
        # the loading screen for every answer of /api/progress
        texts = run_js(["loadingText"], "data.map(loadingText)", [
            {"scanned": False, "done": 0, "total": 0, "liveries": 0, "modelsRoot": None},
            {"scanned": False, "done": 0, "total": 0, "liveries": 0, "modelsRoot": "D:\\MTL"},
            {"scanned": False, "done": 50, "total": 200, "liveries": 1234, "modelsRoot": "D:\\MTL"},
            {"scanned": True, "done": 200, "total": 200, "liveries": 9400, "modelsRoot": "D:\\MTL"},
        ])
        self.assertEqual(texts, [
            {"title": "Starting…", "text": "Looking for your IVAO MTL.", "percent": 0},
            {"title": "Reading your IVAO MTL…", "text": "Reading D:\\MTL", "percent": 0},
            {"title": "Reading your IVAO MTL…", "text": "50 of 200 aircraft folders, 1234 liveries so far", "percent": 25},
            {"title": "Almost ready", "text": "9400 liveries found. Preparing the page…", "percent": 100},
        ])

    def test_ground_handling_texts(self):
        # the lines of the "Ground handling in the MTL models" box for the answers of /api/ground-handling
        b738, b753 = "SimObjects/Airplanes/IVAO_B738/model/model.gltf", "SimObjects/Airplanes/IVAO_B753_AIG/model.pw-normal/model.gltf"
        b753w = "SimObjects/Airplanes/IVAO_B753_AIG/model.pw-winglet/model.gltf"
        statuses = [
            {"available": False},
            {"available": True, "present": [b738, b753, b753w], "removed": [], "damaged": [], "backupExists": False, "backup": "D:\\MTL\\ground_handling_backup"},
            {"available": True, "present": [b738], "removed": [b753], "damaged": ["x.gltf"], "backupExists": True, "backup": "D:\\MTL\\ground_handling_backup"},
            {"available": True, "present": [], "removed": [], "damaged": [], "backupExists": False, "backup": "D:\\MTL\\ground_handling_backup"},
        ]
        self.assertEqual(run_js(["groundHandlingModels", "groundHandlingText"], "data.map(groundHandlingText)", statuses), [
            "",
            "With ground handling: B738, B753_AIG.",
            "With ground handling: B738.\nGround handling removed: B753_AIG.\nAn update with the MTL Installer brings the ground handling back; "
            "remove it again to take it out of the updated models too.\nThese model files can't be read: x.gltf.\nBackup: D:\\MTL\\ground_handling_backup",
            "No model of this MTL has ground handling built in.",
        ])
        empty = {"removed": [], "already": 0, "restored": [], "dropped": [], "failed": []}
        reports = [
            ["remove", dict(empty, removed=[[b738, ["groundservice"]]])],
            ["remove", dict(empty, already=15)],
            ["remove", empty],
            ["remove", dict(empty, failed=[[b738, "Access is denied"]])],
            ["restore", dict(empty, restored=[b738, b753], dropped=[b753w])],
            ["restore", empty],
        ]
        self.assertEqual(run_js(["groundHandlingReportText"], "data.map(([a, r]) => groundHandlingReportText(a, r))", reports), [
            "Removed from 1 model files. You see it the next time you start the simulator.",
            "The ground handling is already removed from all 15 model files that have it.",
            "No model of this MTL has ground handling built in, so nothing was changed.",
            "Could not change " + b738 + ": Access is denied",
            "Put back into 2 model files. You see it the next time you start the simulator.\nThe MTL Installer has replaced 1 model files "
            "since, so they have their ground handling again; their old backups were deleted.",
            "There is no ground handling to put back.",
        ])

    def test_ground_handling_buttons(self):
        # the box is in step 1, hidden until the server says there is an MTL, and only the buttons change anything
        step1 = re.split(r'<section class="step"', INDEX)[1]
        for element in ("groundHandling", "groundHandlingInfo", "groundRemove", "groundRestore", "groundHandlingResult"):
            self.assertIn('id="%s"' % element, step1, element)
        self.assertIn('<details id="groundHandling" class="program" hidden>', step1)
        # "Always remove the ground handling": a setting, and every way of saving a VMR removes it afterwards
        box = re.search(r'<details id="groundHandling".*?</details>', step1, re.S).group(0)
        self.assertIn('<input type="checkbox" id="groundAlways">', box)
        self.assertIn("Apron Life", box)  # why: the built-in vehicles collide with ground handling add-ons
        self.assertIn("alwaysRemoveGroundHandling: state.alwaysRemoveGroundHandling", js_function("currentSettings"))
        self.assertIn('$("groundAlways").checked = state.alwaysRemoveGroundHandling;', js_function("applySettings"))
        self.assertIn("alwaysRemoveGroundHandling", vmr_gui.PAGE_SETTINGS)
        save = re.search(r"^  async function save\(.*?^  }$", APP_JS, re.S | re.M).group(0)
        download = re.search(r"^  async function download\(.*?^  }$", APP_JS, re.S | re.M).group(0)
        self.assertEqual(save.count("await removeGroundHandlingAfterSave();"), 1)
        self.assertEqual(download.count("await removeGroundHandlingAfterSave();"), 2)  # Save as in the window, and the browser download
        after = re.search(r"^  async function removeGroundHandlingAfterSave\(.*?^  }$", APP_JS, re.S | re.M).group(0)
        self.assertIn("if (!state.alwaysRemoveGroundHandling || state.liveries.size === 0) return;", after)
        self.assertIn('groundHandling("remove")', after)
        self.assertNotIn("removeGroundHandlingAfterSave", js_function("updateOutput"))  # not for the preview
        self.assertIn('$("groundRemove").addEventListener("click", () => groundHandling("remove"));', APP_JS)
        self.assertIn('$("groundRestore").addEventListener("click", () => groundHandling("restore"));', APP_JS)
        self.assertEqual(re.findall(r'api\("/api/ground-handling", \{ action: (\w+) \}\)', APP_JS), ["action"])

    def test_python_parse_and_js_build_round_trip(self):
        rules = vmr_gui.parse_vmr(vmr_gui.build_vmr(self.RULES[:2]))
        js = run_js(["buildVmr"], "buildVmr(data, '')", rules)
        self.assertEqual(vmr_gui.parse_vmr(js), rules)


if __name__ == "__main__":
    unittest.main()
