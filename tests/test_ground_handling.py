# create_vmr.py --remove-ground-handling: taking the built-in ground vehicles out of the MTL models, the backup,
# and putting it all back in a run without the option (also after the MTL Installer replaced a model).

import json
import os
import shutil
import stat

from support import (GROUND_HANDLING_MODELS, GROUND_HANDLING_ROOTS, OTHER_MODELS, ServerTestCase, TempDirTestCase,
                     create_vmr, gltf_bytes, make_ground_handling_mtl, run_script, vmr_gui)

BACKUP = create_vmr.GROUND_HANDLING_BACKUP
ALL_MODELS = {**GROUND_HANDLING_MODELS, **OTHER_MODELS}


def roots(data):
    gltf = json.loads(data.decode("utf-8-sig"))
    return [gltf["nodes"][i]["name"] for i in gltf["scenes"][0]["nodes"]]


class GroundHandlingTestCase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.mtl = make_ground_handling_mtl(self.tmp / "IVAO_MTL")
        self.original = self.snapshot()

    def snapshot(self):
        """The bytes of every model file and of layout.json."""
        files = {name: (self.mtl / name).read_bytes() for name in ALL_MODELS}
        if (self.mtl / "layout.json").exists():
            files["layout.json"] = (self.mtl / "layout.json").read_bytes()
        return files

    def run_on(self, mode):
        """Runs the script with --remove-ground-handling ("remove"), --restore-ground-handling ("restore") or neither (None)."""
        script, printed = run_script(self.mtl / "SimObjects" / "Airplanes", self.tmp / "out",
                                     remove_ground_handling=(mode == "remove"), restore_ground_handling=(mode == "restore"))
        return script, printed, script.ground_handling_result

    def layout(self):
        return {entry["path"]: entry for entry in json.loads((self.mtl / "layout.json").read_text(encoding="utf-8"))["content"]}


class RemoveTest(GroundHandlingTestCase):
    def test_takes_only_the_ground_handling_out_of_the_scene(self):
        script, printed, report = self.run_on("remove")
        for name, (names, bom) in GROUND_HANDLING_MODELS.items():
            data = (self.mtl / name).read_bytes()
            self.assertEqual(roots(data), [n for n in names if n not in GROUND_HANDLING_ROOTS], name)
            self.assertEqual(data.startswith(b"\xef\xbb\xbf"), bom, name)
            before, after = json.loads(self.original[name].decode("utf-8-sig")), json.loads(data.decode("utf-8-sig"))
            # the nodes (with the drivers under the B738's groundservice) stay in the file; only the scene changes
            self.assertEqual({k: v for k, v in before.items() if k != "scenes"}, {k: v for k, v in after.items() if k != "scenes"})
            # every byte outside "scenes" stays as it was, also the numbers the json module would write differently
            start = self.original[name].index(b'"scenes":')
            self.assertEqual(data[:start], self.original[name][:start])
            self.assertEqual(data[data.index(b"]}]", start):], self.original[name][self.original[name].index(b"]}]", start):])
            self.assertIn(b"0.16666666666666667", data)
            self.assertIn(name, printed)
        self.assertEqual(len(report["removed"]), len(GROUND_HANDLING_MODELS))
        self.assertIn("removed from %d model files" % len(GROUND_HANDLING_MODELS), printed)

    def test_other_models_are_not_touched(self):
        # the C25C's fuel and power cables and the "groundservice" node under its Body stay
        self.run_on("remove")
        for name in OTHER_MODELS:
            self.assertEqual((self.mtl / name).read_bytes(), self.original[name], name)

    def test_layout_gets_the_new_sizes_and_dates(self):
        before = self.layout()
        self.run_on("remove")
        after = self.layout()
        self.assertEqual(list(before), list(after))
        for name, entry in after.items():
            if name in GROUND_HANDLING_MODELS:
                info = (self.mtl / name).stat()
                self.assertEqual(entry["size"], info.st_size)
                self.assertEqual(entry["date"], info.st_mtime_ns // 100 + create_vmr.FILETIME_1970)
                self.assertNotEqual(entry["size"], before[name]["size"])
            else:
                self.assertEqual(entry, before[name])

    def test_backup_of_every_changed_file(self):
        self.run_on("remove")
        backup = self.mtl / BACKUP
        for name in GROUND_HANDLING_MODELS:
            self.assertEqual((backup / name).read_bytes(), self.original[name], name)
        for name in OTHER_MODELS:
            self.assertFalse((backup / name).exists(), name)
        self.assertEqual((backup / "layout.json").read_bytes(), self.original["layout.json"])
        listed = json.loads((backup / create_vmr.BACKUP_LIST).read_text(encoding="utf-8"))["files"]
        self.assertEqual(sorted(listed), sorted(GROUND_HANDLING_MODELS))
        b738 = listed["SimObjects/Airplanes/IVAO_B738/model/model.gltf"]
        self.assertEqual(b738["nodes"], ["groundservice"])
        self.assertEqual(b738["layout"]["date"], 133891175360000000 + sorted(ALL_MODELS).index("SimObjects/Airplanes/IVAO_B738/model/model.gltf"))

    def test_second_run_changes_nothing(self):
        self.run_on("remove")
        changed = self.snapshot()
        backup = (self.mtl / BACKUP / create_vmr.BACKUP_LIST).read_bytes()
        script, printed, report = self.run_on("remove")
        self.assertEqual(self.snapshot(), changed)
        self.assertEqual((self.mtl / BACKUP / create_vmr.BACKUP_LIST).read_bytes(), backup)
        self.assertEqual(report["removed"], [])
        self.assertIn("already removed from all %d model files" % len(GROUND_HANDLING_MODELS), printed)

    def test_mtl_without_ground_handling(self):
        for name in GROUND_HANDLING_MODELS:
            (self.mtl / name).unlink()
        script, printed, report = self.run_on("remove")
        self.assertIn("No model of this MTL has ground handling built in", printed)
        self.assertFalse((self.mtl / BACKUP).exists())
        self.assertEqual((self.mtl / "layout.json").read_bytes(), self.original["layout.json"])

    def test_without_layout_json(self):
        (self.mtl / "layout.json").unlink()
        script, printed, report = self.run_on("remove")
        self.assertEqual(len(report["removed"]), len(GROUND_HANDLING_MODELS))
        self.assertEqual(report["failed"], [])
        self.assertFalse((self.mtl / "layout.json").exists())
        self.run_on("restore")
        self.assertEqual(self.snapshot(), {name: data for name, data in self.original.items() if name != "layout.json"})

    def test_broken_model_file_is_reported_and_the_others_are_done(self):
        broken = self.mtl / "SimObjects/Airplanes/IVAO_A359/model/model.gltf"
        broken.write_bytes(b'{"nodes":[{"name":"groundservice"}],"scenes":[{"nodes":[0]')
        script, printed, report = self.run_on("remove")
        self.assertEqual([name for name, _ in report["failed"]], ["SimObjects/Airplanes/IVAO_A359/model/model.gltf"])
        self.assertIn("could not be changed", printed)
        self.assertEqual(len(report["removed"]), len(GROUND_HANDLING_MODELS) - 1)
        self.assertFalse((self.mtl / BACKUP / "SimObjects/Airplanes/IVAO_A359/model/model.gltf").exists())

    def test_read_only_model_file_is_reported_and_left_as_it_is(self):
        path = self.mtl / "SimObjects/Airplanes/IVAO_B738/model/model.gltf"
        os.chmod(path, stat.S_IREAD)
        try:
            script, printed, report = self.run_on("remove")
            self.assertEqual(path.read_bytes(), self.original["SimObjects/Airplanes/IVAO_B738/model/model.gltf"])
            self.assertIn("SimObjects/Airplanes/IVAO_B738/model/model.gltf", [name for name, _ in report["failed"]])
            # its layout.json entry still describes the file as it is
            self.assertEqual(self.layout()["SimObjects/Airplanes/IVAO_B738/model/model.gltf"]["size"], path.stat().st_size)
            # and a run without the option puts the rest back and forgets this one, which never changed
            script, _, report = self.run_on("restore")
            self.assertEqual(self.snapshot()["SimObjects/Airplanes/IVAO_A359/model/model.gltf"], self.original["SimObjects/Airplanes/IVAO_A359/model/model.gltf"])
            self.assertFalse((self.mtl / BACKUP).exists())
        finally:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)


class RestoreTest(GroundHandlingTestCase):
    def test_restore_puts_everything_back(self):
        self.run_on("remove")
        script, printed, report = self.run_on("restore")
        self.assertEqual(self.snapshot(), self.original)  # layout.json too, with the original dates
        self.assertFalse((self.mtl / BACKUP).exists())
        self.assertEqual(sorted(report["restored"]), sorted(GROUND_HANDLING_MODELS))
        self.assertIn("put back into %d model files" % len(GROUND_HANDLING_MODELS), printed)

    def test_a_run_without_an_option_leaves_the_models_alone(self):
        self.run_on("remove")
        changed = self.snapshot()
        backup = (self.mtl / BACKUP / create_vmr.BACKUP_LIST).read_bytes()
        script, printed, report = self.run_on(None)
        self.assertIsNone(report)
        self.assertEqual(self.snapshot(), changed)
        self.assertEqual((self.mtl / BACKUP / create_vmr.BACKUP_LIST).read_bytes(), backup)
        self.assertNotIn("ground handling", printed.lower())

    def test_both_options_change_nothing(self):
        script, printed = run_script(self.mtl / "SimObjects" / "Airplanes", self.tmp / "out",
                                     remove_ground_handling=True, restore_ground_handling=True)
        self.assertEqual(self.snapshot(), self.original)
        self.assertIn("can't be used together", printed)

    def test_nothing_to_put_back(self):
        script, printed, report = self.run_on("restore")
        self.assertEqual(self.snapshot(), self.original)
        self.assertFalse((self.mtl / BACKUP).exists())
        self.assertIn("There is no ground handling to put back", printed)

    def test_model_replaced_by_the_installer_is_kept(self):
        self.run_on("remove")
        # The MTL Installer updates the B738: a new file with its ground handling, and a new layout.json entry.
        name = "SimObjects/Airplanes/IVAO_B738/model/model.gltf"
        new = gltf_bytes(["Aircraft", "Winglets", "groundservice"])
        (self.mtl / name).write_bytes(new)
        script, printed, report = self.run_on("restore")
        self.assertEqual((self.mtl / name).read_bytes(), new)
        self.assertEqual(report["dropped"], [name])
        self.assertIn("The IVAO MTL Installer has replaced these model files", printed)
        self.assertEqual(self.layout()[name]["size"], len(new))
        for other in GROUND_HANDLING_MODELS:
            if other != name:
                self.assertEqual((self.mtl / other).read_bytes(), self.original[other], other)
        self.assertFalse((self.mtl / BACKUP).exists())

    def test_model_removed_by_the_installer(self):
        self.run_on("remove")
        name = "SimObjects/Airplanes/IVAO_RFAL/model/model.gltf"
        (self.mtl / name).unlink()
        script, _, report = self.run_on("restore")
        self.assertEqual(report["dropped"], [name])
        self.assertFalse((self.mtl / name).exists())
        self.assertFalse((self.mtl / BACKUP).exists())

    def test_removing_again_after_an_update_backs_up_the_new_file(self):
        self.run_on("remove")
        name = "SimObjects/Airplanes/IVAO_B738/model/model.gltf"
        new = gltf_bytes(["Aircraft", "Winglets", "groundservice"])
        (self.mtl / name).write_bytes(new)
        script, _, report = self.run_on("remove")
        self.assertEqual([n for n, _ in report["removed"]], [name])
        self.assertEqual(roots((self.mtl / name).read_bytes()), ["Aircraft", "Winglets"])
        self.assertEqual((self.mtl / BACKUP / name).read_bytes(), new)
        self.run_on("restore")
        self.assertEqual((self.mtl / name).read_bytes(), new)

    def test_a_new_model_with_ground_handling_keeps_the_other_backups(self):
        # An MTL update brings a new type with ground handling. Removing it again (the button, or "Always remove the
        # ground handling" on every save) backs up the new model and leaves the backups of the others exactly as they
        # were: they are still the originals of files this run doesn't touch.
        self.run_on("remove")
        backup = self.mtl / BACKUP
        before = {p.relative_to(backup).as_posix(): p.read_bytes() for p in backup.rglob("*") if p.is_file()}
        listed_before = json.loads((backup / create_vmr.BACKUP_LIST).read_text(encoding="utf-8"))["files"]
        new_name = "SimObjects/Airplanes/IVAO_A21N/model/model.gltf"
        new = gltf_bytes(["Aircraft", "groundservice"])
        (self.mtl / new_name).parent.mkdir(parents=True)
        (self.mtl / new_name).write_bytes(new)
        for _ in range(3):  # also when it is done again and again
            script, _, report = self.run_on("remove")
        after = {p.relative_to(backup).as_posix(): p.read_bytes() for p in backup.rglob("*") if p.is_file()}
        listed_after = json.loads((backup / create_vmr.BACKUP_LIST).read_text(encoding="utf-8"))["files"]
        for name, data in before.items():
            if name != create_vmr.BACKUP_LIST:
                self.assertEqual(after[name], data, name)  # the old backups, and the layout.json of the first removal
        self.assertEqual(after[new_name], new)
        self.assertEqual({k: v for k, v in listed_after.items() if k != new_name}, listed_before)
        self.assertEqual(listed_after[new_name]["nodes"], ["groundservice"])
        self.assertEqual(report["already"], len(GROUND_HANDLING_MODELS) + 1)
        # and restoring brings everything back, the new model too
        script, _, report = self.run_on("restore")
        self.assertEqual(sorted(report["restored"]), sorted(list(GROUND_HANDLING_MODELS) + [new_name]))
        self.assertEqual((self.mtl / new_name).read_bytes(), new)
        for name in GROUND_HANDLING_MODELS:
            self.assertEqual((self.mtl / name).read_bytes(), self.original[name], name)

    def test_damaged_backup_is_not_put_back(self):
        self.run_on("remove")
        name = "SimObjects/Airplanes/IVAO_A359/model/model.gltf"
        changed = (self.mtl / name).read_bytes()
        (self.mtl / BACKUP / name).write_bytes(b"damaged")
        script, printed, report = self.run_on("restore")
        self.assertEqual((self.mtl / name).read_bytes(), changed)
        self.assertIn("missing or damaged", printed)
        # the backup and its entry are kept, so that the problem is reported again; everything else is back
        listed = json.loads((self.mtl / BACKUP / create_vmr.BACKUP_LIST).read_text(encoding="utf-8"))["files"]
        self.assertEqual(list(listed), [name])
        self.assertEqual(len(report["restored"]), len(GROUND_HANDLING_MODELS) - 1)

    def test_unreadable_backup_list_changes_nothing(self):
        self.run_on("remove")
        changed = self.snapshot()
        (self.mtl / BACKUP / create_vmr.BACKUP_LIST).write_text("{broken", encoding="utf-8")
        for mode in ("restore", "remove"):
            script, printed, report = self.run_on(mode)
            self.assertEqual(self.snapshot(), changed)
            self.assertIn("the list of backups can't be read", printed)
        self.assertTrue((self.mtl / BACKUP / "SimObjects/Airplanes/IVAO_B738/model/model.gltf").exists())

    def test_crlf_layout_keeps_its_line_endings(self):
        layout = self.mtl / "layout.json"
        layout.write_bytes(layout.read_bytes().replace(b"\n", b"\r\n"))
        original = layout.read_bytes()
        self.run_on("remove")
        self.assertNotIn(b"\n", layout.read_bytes().replace(b"\r\n", b""))
        self.run_on("restore")
        self.assertEqual(layout.read_bytes(), original)


class OtherLibraryTest(TempDirTestCase):
    def test_aig_is_left_alone(self):
        mtl = make_ground_handling_mtl(self.tmp / "IVAO_MTL")
        name = "SimObjects/Airplanes/IVAO_B738/model/model.gltf"
        before = (mtl / name).read_bytes()
        _, printed = run_script(mtl / "SimObjects" / "Airplanes", self.tmp / "out", lib="aig", output_file="aig.vmr",
                                remove_ground_handling=True)
        self.assertEqual((mtl / name).read_bytes(), before)
        self.assertIn("work with the IVAO MTL only", printed)


class StatusTest(GroundHandlingTestCase):
    def test_status_follows_removal_restore_and_updates(self):
        airplanes = self.mtl / "SimObjects" / "Airplanes"
        status = create_vmr.ground_handling_status(airplanes)
        self.assertEqual(status, {"present": sorted(GROUND_HANDLING_MODELS), "removed": [], "damaged": []})
        self.run_on("remove")
        self.assertEqual(create_vmr.ground_handling_status(airplanes), {"present": [], "removed": sorted(GROUND_HANDLING_MODELS), "damaged": []})
        # an update by the MTL Installer brings the ground handling of the B738 back
        name = "SimObjects/Airplanes/IVAO_B738/model/model.gltf"
        (self.mtl / name).write_bytes(gltf_bytes(["Aircraft", "groundservice"]) + b" ")
        (self.mtl / "SimObjects/Airplanes/IVAO_A320/model/model.gltf").write_bytes(b"{broken groundservice")
        status = create_vmr.ground_handling_status(airplanes)
        self.assertEqual(status["present"], [name])
        self.assertEqual(status["damaged"], ["SimObjects/Airplanes/IVAO_A320/model/model.gltf"])
        self.assertEqual(len(status["removed"]), len(GROUND_HANDLING_MODELS) - 1)

    def test_status_changes_nothing(self):
        self.run_on("remove")
        changed = self.snapshot()
        files = sorted(p for p in self.mtl.rglob("*"))
        create_vmr.ground_handling_status(self.mtl / "SimObjects" / "Airplanes")
        self.assertEqual(self.snapshot(), changed)
        self.assertEqual(sorted(p for p in self.mtl.rglob("*")), files)

    def test_the_functions_take_any_mtl_and_return_their_own_report(self):
        # vmr_gui.py calls them with the MTL it uses, without the script's globals
        airplanes = self.mtl / "SimObjects" / "Airplanes"
        report = create_vmr.remove_ground_handling_from(airplanes)
        self.assertEqual(len(report["removed"]), len(GROUND_HANDLING_MODELS))
        self.assertEqual(create_vmr.remove_ground_handling_from(airplanes)["already"], len(GROUND_HANDLING_MODELS))
        self.assertEqual(sorted(create_vmr.restore_ground_handling_to(airplanes)["restored"]), sorted(GROUND_HANDLING_MODELS))
        self.assertEqual(self.snapshot(), self.original)


class GuiTest(ServerTestCase):
    """The two buttons of the GUI (/api/ground-handling) on the MTL the server uses."""
    make_fake_mtl = staticmethod(lambda root: make_ground_handling_mtl(root))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.original = {name: (cls.mtl / name).read_bytes() for name in ALL_MODELS}
        cls.original["layout.json"] = (cls.mtl / "layout.json").read_bytes()

    def setUp(self):
        # every test starts with the MTL as it was installed
        for name, data in self.original.items():
            (self.mtl / name).write_bytes(data)
        shutil.rmtree(self.mtl / BACKUP, ignore_errors=True)

    def snapshot(self):
        return {name: (self.mtl / name).read_bytes() for name in self.original}

    def get_status(self):
        status, _, body = self.request("GET", "/api/ground-handling")
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_status_changes_nothing(self):
        data = self.get_status()
        self.assertEqual(data["present"], sorted(GROUND_HANDLING_MODELS))
        self.assertEqual((data["removed"], data["damaged"], data["backupExists"], data["report"]), ([], [], False, None))
        self.assertEqual(data["backup"], str(self.mtl / BACKUP))
        self.assertEqual(self.snapshot(), self.original)
        self.assertFalse((self.mtl / BACKUP).exists())

    def test_remove_and_restore(self):
        status, _, body = self.post_json("/api/ground-handling", {"action": "remove"})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(sorted(name for name, _ in data["report"]["removed"]), sorted(GROUND_HANDLING_MODELS))
        self.assertEqual((data["present"], data["removed"], data["backupExists"]), ([], sorted(GROUND_HANDLING_MODELS), True))
        self.assertEqual(roots((self.mtl / "SimObjects/Airplanes/IVAO_B738/model/model.gltf").read_bytes()), ["Aircraft"])
        # the same as create_vmr.py: a second removal changes nothing
        data = json.loads(self.post_json("/api/ground-handling", {"action": "remove"})[2])
        self.assertEqual((data["report"]["removed"], data["report"]["already"]), ([], len(GROUND_HANDLING_MODELS)))
        data = json.loads(self.post_json("/api/ground-handling", {"action": "restore"})[2])
        self.assertEqual(sorted(data["report"]["restored"]), sorted(GROUND_HANDLING_MODELS))
        self.assertEqual((data["present"], data["removed"], data["backupExists"]), (sorted(GROUND_HANDLING_MODELS), [], False))
        self.assertEqual(self.snapshot(), self.original)

    def test_only_the_mtl_in_use(self):
        # a request can't name another folder: the server always works on the MTL it reads (invariant 6)
        other = make_ground_handling_mtl(self.tmp / "other" / "IVAO_MTL")
        before = (other / "SimObjects/Airplanes/IVAO_B738/model/model.gltf").read_bytes()
        self.post_json("/api/ground-handling", {"action": "remove", "airplanes": str(other / "SimObjects" / "Airplanes"),
                                                 "modelsRoot": str(other)})
        self.assertEqual((other / "SimObjects/Airplanes/IVAO_B738/model/model.gltf").read_bytes(), before)
        self.assertFalse((other / BACKUP).exists())
        self.assertTrue((self.mtl / BACKUP).exists())

    def test_unknown_action_and_wrong_requests(self):
        for body in ({}, {"action": "delete"}, {"action": None}):
            status, _, _ = self.post_json("/api/ground-handling", body)
            self.assertEqual(status, 400, body)
        status, _, _ = self.request("POST", "/api/ground-handling", "action=remove", {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 415)
        status, _, _ = self.request("POST", "/api/ground-handling", '{"action":"remove"}', {"Content-Type": "application/json", "Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.snapshot(), self.original)

    def test_without_an_mtl(self):
        self.assertEqual(vmr_gui.App(None).ground_handling("remove"), {"available": False})
        self.assertEqual(vmr_gui.App(self.tmp / "missing").ground_handling(), {"available": False})


class JsonMemberSpanTest(TempDirTestCase):
    def test_finds_the_member_in_compact_and_indented_json(self):
        for text in ('{"a":[1,{"scenes":0}],"scenes":[{"nodes":[0,1]}],"z":"}"}',
                     '{\n  "a" : [1, {"scenes": 0}],\n  "scenes" : [ {"nodes": [0, 1]} ] ,\n  "z": "}"\n}'):
            start, end = create_vmr.json_member_span(text, "scenes")
            self.assertEqual(json.loads(text[start:end]), [{"nodes": [0, 1]}], text)
        self.assertIsNone(create_vmr.json_member_span('{"a":1}', "scenes"))
        self.assertIsNone(create_vmr.json_member_span('[1]', "scenes"))

    def test_detach_leaves_a_file_without_ground_handling_alone(self):
        text = gltf_bytes(["Aircraft"]).decode("utf-8")
        self.assertEqual(create_vmr.detach_ground_handling(text), (text, []))
        self.assertEqual(create_vmr.detach_ground_handling('{"nodes":"x","scenes":[]}'), ('{"nodes":"x","scenes":[]}', []))


if __name__ == "__main__":
    import unittest
    unittest.main()
