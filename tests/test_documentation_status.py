"""Regression guards against false closure and stale documentation navigation."""

from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.check_documentation_status import (
    INVENTORY,
    REGISTRY,
    ROOT,
    document_role,
    git_index_paths,
    local_link_errors,
    normalized_hash,
    read_json,
    validate_current_apks,
    validate_diagnostic_pilot,
    validate_installed_receipt,
    validate_inventory,
    validate_primary_video_pilot,
    validate_readonly_video_pilot,
    validate_registry,
    validate_status_report,
)


class DocumentationStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = copy.deepcopy(read_json(ROOT, REGISTRY))

    def test_recorded_status_is_consistent(self) -> None:
        self.assertEqual(validate_registry(ROOT, self.registry), [])

    def test_probe_source_cannot_claim_installed_media_or_omit_authorization(self) -> None:
        for key, value in (("runtimeInstalled", True), ("mediaControlInstalled", True),
                           ("implementationAuthorizedNow", False), ("prototypeScope", "full_control")):
            with self.subTest(key=key):
                changed = copy.deepcopy(self.registry)
                changed["directMedia"].update(state="PROTOTYPE_SOURCE", runtimeInstalled=False,
                                              mediaControlInstalled=False, implementationAuthorizedNow=True,
                                              prototypeScope="diagnostic_echo_only")
                changed["directMedia"][key] = value
                self.assertTrue(any("Direct probe source" in error for error in validate_registry(ROOT, changed)))

    def test_probe_evidence_cannot_be_omitted(self) -> None:
        self.registry["directMedia"]["implementationEvidence"] = "docs/absent-probe.md"
        self.assertIn("Direct probe implementation evidence is missing", validate_registry(ROOT, self.registry))

    def test_installed_echo_pilot_requires_exact_finite_receipt_and_scope(self) -> None:
        device = "753fd530-2f19-4e5e-98ba-769863678141"
        pilot = {"enabled": True, "scope": "diagnostic_echo_only", "deviceIds": [device],
                 "mediaControlInstalled": False, "channelAccepted": False}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "pilot.json"
            path.write_text(json.dumps({"runtimeInstalled": True, "diagnosticPilot": pilot}), encoding="utf-8")
            direct = {"runtimeInstalled": True, "pilotCurrentlyEnabled": True,
                      "prototypeScope": "diagnostic_echo_only", "mediaControlInstalled": False,
                      "pilotEvidence": path.name, "pilotDeviceIds": [device],
                      "pilotEvidenceSha256NormalizedLf": normalized_hash(path)}
            self.assertEqual(validate_diagnostic_pilot(root, direct), [])
            for key, value in (("deviceIds", []), ("deviceIds", [device, device]),
                               ("deviceIds", ["arbitrary"]), ("channelAccepted", True),
                               ("mediaControlInstalled", True), ("enabled", False),
                               ("scope", "full_control")):
                with self.subTest(key=key, value=value):
                    changed = pilot | {key: value}
                    path.write_text(json.dumps({"runtimeInstalled": True, "diagnosticPilot": changed}), encoding="utf-8")
                    bound = direct | {"pilotEvidenceSha256NormalizedLf": normalized_hash(path)}
                    self.assertTrue(validate_diagnostic_pilot(root, bound))
            self.assertTrue(validate_diagnostic_pilot(root, direct))

    def test_readonly_video_receipt_requires_exact_updated_apk_and_keeps_input_unaccepted(self) -> None:
        device = "753fd530-2f19-4e5e-98ba-769863678141"
        pilot = dict(enabled=True, scope="readonly_video_v1", deviceIds=[device],
                     readOnlyVideoInstalled=True, directInputInstalled=False,
                     mediaControlInstalled=False, videoAccepted=False)
        apk = dict(versionCode=10251, sha256="a" * 64, installedPackageSha256="a" * 64)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "pilot.json"

            def bound(picture=pilot, package=apk):
                path.write_text(json.dumps(dict(runtimeInstalled=True, diagnosticPilot=picture, apk=package)), encoding="utf-8")
                return dict(pilotEvidence=path.name, pilotEvidenceSha256NormalizedLf=normalized_hash(path),
                            pilotCurrentlyEnabled=True, pilotDeviceIds=[device])

            self.assertEqual(validate_readonly_video_pilot(root, bound()), [])
            for key, value in (("deviceIds", [device, device]), ("scope", "diagnostic_echo_only"),
                               ("directInputInstalled", True), ("mediaControlInstalled", True),
                               ("readOnlyVideoInstalled", False), ("videoAccepted", True)):
                with self.subTest(key=key):
                    self.assertTrue(validate_readonly_video_pilot(root, bound(pilot | {key: value})))
            for key, value in (("versionCode", 10250), ("versionCode", True), ("sha256", "wrong"),
                               ("installedPackageSha256", "b" * 64)):
                with self.subTest(key=key):
                    self.assertTrue(validate_readonly_video_pilot(root, bound(package=apk | {key: value})))
            direct = bound()
            path.write_text("{}", encoding="utf-8")
            self.assertTrue(validate_readonly_video_pilot(root, direct))

    def test_primary_video_requires_every_installed_hash_and_keeps_locality_and_latency_unaccepted(self) -> None:
        devices = ["414ce0e9-4b93-4f96-b9ca-ee675f53835e", "753fd530-2f19-4e5e-98ba-769863678141"]
        pilot = dict(enabled=True, scope="primary_video_v1", deviceIds=devices, primaryVideoInstalled=True,
                     directInputInstalled=False, mediaControlInstalled=False, productionAccepted=False)
        apk = dict(versionCode=10252, sha256="a" * 64, installedDevices=[
            dict(deviceId=d, versionCode=10252, installedPackageSha256="a" * 64) for d in devices])
        observation = dict(deviceId=devices[0], framesPresented=1804, transport="direct_webrtc",
                           controlTransport="server_websocket", localhostRouteProven=False, latencySlaAccepted=False)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "primary.json"

            def bound(picture=pilot, package=apk, sample=observation):
                path.write_text(json.dumps(dict(runtimeInstalled=True, diagnosticPilot=picture, apk=package,
                                               browser=dict(primaryObservation=sample))), encoding="utf-8")
                return dict(pilotEvidence=path.name, pilotEvidenceSha256NormalizedLf=normalized_hash(path),
                            pilotCurrentlyEnabled=True, pilotDeviceIds=devices, primaryVideoObserved=True)

            self.assertEqual(validate_primary_video_pilot(root, bound()), [])
            for key, value in (("deviceIds", []), ("deviceIds", devices * 2), ("deviceIds", [1]),
                               ("scope", "full_control"), ("directInputInstalled", True),
                               ("mediaControlInstalled", True), ("productionAccepted", True)):
                with self.subTest(key=key):
                    self.assertTrue(validate_primary_video_pilot(root, bound(pilot | {key: value})))
            for package in [apk | {"versionCode": True}, apk | {"versionCode": 10251},
                            apk | {"sha256": "wrong"}, apk | {"installedDevices": apk["installedDevices"][:1]},
                            apk | {"installedDevices": [apk["installedDevices"][0]] * 2},
                            apk | {"installedDevices": [None, None]},
                            apk | {"installedDevices": [apk["installedDevices"][0] | {"installedPackageSha256": "b" * 64},
                                                       apk["installedDevices"][1]]}]:
                with self.subTest(package=package):
                    self.assertTrue(validate_primary_video_pilot(root, bound(package=package)))
            for key, value in (("framesPresented", 0), ("framesPresented", True), ("deviceId", "ungranted"),
                               ("transport", "server_websocket"), ("controlTransport", "direct_webrtc"),
                               ("localhostRouteProven", True), ("latencySlaAccepted", True)):
                with self.subTest(key=key):
                    self.assertTrue(validate_primary_video_pilot(root, bound(sample=observation | {key: value})))
            direct = bound()
            path.write_text("{}", encoding="utf-8")
            self.assertTrue(validate_primary_video_pilot(root, direct))

    def test_direct_media_installation_requires_updated_hashes_without_accepting_input_execution(self) -> None:
        device = "414ce0e9-4b93-4f96-b9ca-ee675f53835e"
        pilot = dict(enabled=True, scope="primary_video_and_input_v1", deviceIds=[device],
                     primaryVideoInstalled=True, directInputInstalled=True, mediaControlInstalled=True,
                     directInputAccepted=False, productionAccepted=False)
        apk = dict(versionCode=10255, sha256="a" * 64, installedDevices=[
            dict(deviceId=device, versionCode=10255, installedPackageSha256="a" * 64)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "direct.json"

            def bound(picture=pilot, package=apk):
                path.write_text(json.dumps(dict(runtimeInstalled=True, diagnosticPilot=picture, apk=package)), encoding="utf-8")
                return dict(pilotEvidence=path.name, pilotEvidenceSha256NormalizedLf=normalized_hash(path),
                            pilotCurrentlyEnabled=True, pilotDeviceIds=[device], primaryVideoObserved=False)

            self.assertEqual(validate_primary_video_pilot(root, bound(), with_direct_input=True), [])
            for key, value in (("directInputAccepted", True), ("productionAccepted", True),
                               ("directInputInstalled", False), ("mediaControlInstalled", False),
                               ("scope", "primary_video_v1")):
                with self.subTest(key=key):
                    self.assertTrue(validate_primary_video_pilot(root, bound(picture=pilot | {key: value}), with_direct_input=True))
            for package in (apk | {"versionCode": 10254}, apk | {"installedDevices": []},
                            apk | {"installedDevices": [apk["installedDevices"][0] | {"installedPackageSha256": "b" * 64}]}):
                with self.subTest(package=package):
                    self.assertTrue(validate_primary_video_pilot(root, bound(package=package), with_direct_input=True))

    def test_direct_media_registry_keeps_execution_and_production_unaccepted(self) -> None:
        base = dict(state="DIRECT_MEDIA_PILOT_INSTALLED", implementationAuthorizedNow=True,
                    prototypeScope="primary_video_and_input_v1", runtimeInstalled=True, primaryVideoInstalled=True,
                    readOnlyVideoInstalled=True, primaryVideoObserved=False, directInputInstalled=True,
                    mediaControlInstalled=True, directInputAccepted=False, productionAccepted=False)
        for key, value in (("directInputAccepted", True), ("mediaControlInstalled", False),
                           ("productionAccepted", True), ("implementationAuthorizedNow", False)):
            with self.subTest(key=key):
                changed = copy.deepcopy(self.registry)
                changed["directMedia"].update(base | {key: value})
                self.assertIn("Direct media installation cannot imply direct input or production acceptance",
                              validate_registry(ROOT, changed))

    def test_observed_direct_input_needs_native_receipts_for_the_same_device_and_no_server_events(self) -> None:
        device = "414ce0e9-4b93-4f96-b9ca-ee675f53835e"
        pilot = dict(enabled=True, scope="primary_video_and_input_v1", deviceIds=[device],
                     primaryVideoInstalled=True, directInputInstalled=True, mediaControlInstalled=True,
                     directInputAccepted=False, productionAccepted=False)
        apk = dict(versionCode=10260, sha256="a" * 64, installedDevices=[
            dict(deviceId=device, versionCode=10260, installedPackageSha256="a" * 64)])
        observation = dict(deviceId=device, framesPresented=100, transport="direct_webrtc",
                           controlTransport="direct_webrtc", localhostRouteProven=False, latencySlaAccepted=False)
        gesture = dict(deviceId=device, sentEvents=13, nativeInputReceipts=13,
                       nativeDownConfirmed=True, nativeMoveReceipts=11, nativeUpConfirmed=True, serverTouchEvents=0)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "observed.json"

            def validate(gestures):
                path.write_text(json.dumps(dict(runtimeInstalled=True, diagnosticPilot=pilot, apk=apk,
                    browser=dict(primaryObservation=observation, nativeGestureObservations=gestures))), encoding="utf-8")
                direct = dict(pilotEvidence=path.name, pilotEvidenceSha256NormalizedLf=normalized_hash(path),
                              pilotCurrentlyEnabled=True, pilotDeviceIds=[device], primaryVideoObserved=True)
                return validate_primary_video_pilot(root, direct, with_direct_input=True)

            self.assertEqual(validate([gesture]), [])
            self.assertEqual(validate([gesture | {"nativeInputReceipts": 12, "nativeMoveReceipts": 10}]), [])
            for rows in (None, [], [None], [gesture | {"deviceId": "unrelated"}],
                         [gesture | {"sentEvents": True}], [gesture | {"sentEvents": 0}],
                         [gesture | {"nativeInputReceipts": 1}], [gesture | {"nativeInputReceipts": 14}],
                         [gesture | {"nativeInputReceipts": True}], [gesture | {"nativeDownConfirmed": False}],
                         [gesture | {"nativeMoveReceipts": 0}], [gesture | {"nativeMoveReceipts": True}],
                         [gesture | {"nativeUpConfirmed": False}], [gesture | {"serverTouchEvents": 1}],
                         [gesture | {"serverTouchEvents": False}]):
                with self.subTest(rows=rows):
                    self.assertTrue(validate(rows))

    def test_primary_registry_cannot_claim_direct_input_or_production_from_video_installation(self) -> None:
        base = dict(state="PRIMARY_VIDEO_PILOT_INSTALLED", implementationAuthorizedNow=True,
                    prototypeScope="primary_video_v1", runtimeInstalled=True, primaryVideoInstalled=True,
                    readOnlyVideoInstalled=True, primaryVideoObserved=True, directInputInstalled=False,
                    mediaControlInstalled=False, productionAccepted=False)
        for key, value in (("directInputInstalled", True), ("mediaControlInstalled", True),
                           ("productionAccepted", True), ("primaryVideoObserved", 1),
                           ("primaryVideoInstalled", False), ("implementationAuthorizedNow", False)):
            with self.subTest(key=key):
                changed = copy.deepcopy(self.registry)
                changed["directMedia"].update(base | {key: value})
                self.assertIn("Primary video pilot cannot imply direct input or production acceptance",
                              validate_registry(ROOT, changed))

    def test_cannot_close_an_item_by_changing_only_its_state(self) -> None:
        self.registry["items"][17]["state"] = "ACCEPTED_RECORDED_SCOPE"
        errors = validate_registry(ROOT, self.registry)
        self.assertTrue(any("EP-018: accepted without" in error for error in errors))
        self.assertTrue(any("counts disagree" in error for error in errors))

    def test_duplicate_product_id_is_rejected(self) -> None:
        self.registry["items"][-1]["id"] = "EP-001"
        self.assertTrue(any("unique baseline IDs" in e for e in validate_registry(ROOT, self.registry)))

    def test_unrelated_valid_receipt_cannot_close_a_new_item(self) -> None:
        item = self.registry["items"][17]
        accepted = self.registry["items"][0]
        item["state"], item["progress"] = "ACCEPTED_RECORDED_SCOPE", "ACCEPTED_FINITE"
        item["acceptanceEvidence"] = accepted["acceptanceEvidence"]
        item["acceptanceEvidenceSha256NormalizedLf"] = accepted["acceptanceEvidenceSha256NormalizedLf"]
        self.registry["counts"]["acceptedRecordedScope"] += 1
        self.registry["counts"]["open"] -= 1
        self.assertIn("EP-018: receipt does not admit this item in its recorded batch", validate_registry(ROOT, self.registry))

    def test_cannot_silently_remove_acceptance_criteria(self) -> None:
        self.registry["items"][0]["acceptanceCriteria"].pop()
        self.assertIn("EP-001: changed baseline acceptanceCriteria", validate_registry(ROOT, self.registry))

    def test_frozen_receipt_fingerprint_change_is_rejected(self) -> None:
        self.registry["items"][0]["acceptanceEvidenceSha256NormalizedLf"] = "0" * 64
        self.assertIn("EP-001: frozen closure receipt fingerprint mismatch", validate_registry(ROOT, self.registry))

    def test_partial_canary_does_not_authorize_fleet_closure(self) -> None:
        self.registry["items"][17]["fleetAccepted"] = True
        self.assertIn("EP-018: fleet acceptance is not supported by this ledger", validate_registry(ROOT, self.registry))

    def test_source_fix_cannot_be_reported_installed(self) -> None:
        self.registry["pendingCorrections"].append({
            "id": "UNDELIVERED", "installed": True,
            "evidence": "docs/audits/2026-10-09/STUDIO-RECORDER-CLOCK-FIX.md",
        })
        self.assertTrue(any("incorrectly marked installed" in e for e in validate_registry(ROOT, self.registry)))

    def test_installed_correction_cannot_invent_delivery_or_runtime_acceptance(self) -> None:
        for key, value in (("deliveryEvidenceSha256NormalizedLf", "0" * 64),
                           ("id", "UNDELIVERED_CORRECTION"), ("runtimeAccepted", True),
                           ("installedRevision", "0" * 40)):
            with self.subTest(key=key):
                changed = copy.deepcopy(self.registry)
                changed["installedCorrections"][0][key] = value
                self.assertTrue(any("Installed correction" in error for error in validate_registry(ROOT, changed)))

    def test_completed_correction_fingerprint_is_required(self) -> None:
        self.registry["completedCorrections"][0]["evidenceSha256NormalizedLf"] = "0" * 64
        self.assertIn("Completed correction receipt missing or fingerprint mismatch", validate_registry(ROOT, self.registry))

    def test_unrelated_receipt_cannot_admit_a_completed_correction(self) -> None:
        correction = self.registry["completedCorrections"][0]
        correction["evidence"] = self.registry["items"][0]["acceptanceEvidence"]
        correction["evidenceSha256NormalizedLf"] = normalized_hash(ROOT / correction["evidence"])
        self.assertIn("Completed correction does not match its installed finite receipt", validate_registry(ROOT, self.registry))

    def test_current_installed_ui_cannot_drift_from_referenced_receipt(self) -> None:
        self.registry["installed"]["ui"] = "0" * 40
        self.assertIn("Installed UI does not match referenced observation receipt", validate_registry(ROOT, self.registry))

    def test_current_installed_api_cannot_drift_from_referenced_receipt(self) -> None:
        self.registry["installed"]["api"] = "0" * 40
        self.assertIn("Installed API does not match referenced observation receipt", validate_registry(ROOT, self.registry))

    def test_current_installed_receipt_fingerprint_is_required(self) -> None:
        self.registry["installed"]["evidenceSha256NormalizedLf"] = "0" * 64
        self.assertIn("Installed observation receipt fingerprint mismatch", validate_registry(ROOT, self.registry))

    def test_pilot_apk_cannot_be_promoted_from_a_built_file_or_reported_version_alone(self) -> None:
        for key, value in (("versionCode", 10300), ("versionCode", True), ("apkSha256", "0" * 64),
                           ("sourceRevision", "0" * 40), ("version", "1.3.0")):
            with self.subTest(key=key):
                changed = copy.deepcopy(self.registry["installed"])
                changed["pilotApk"][key] = value
                self.assertIn("Pilot APK version/source/hash does not match installed package evidence",
                              validate_current_apks(ROOT, changed))

    def test_current_fleet_cannot_reuse_a_larger_historical_delivery_count(self) -> None:
        changed = copy.deepcopy(self.registry["installed"])
        changed["fleetApkEvidence"]["installedCount"] += 1
        self.assertIn("Current APK fleet count does not match unique installed packages",
                      validate_current_apks(ROOT, changed))

    def test_current_apk_evidence_is_frozen_separately_from_runtime_identity(self) -> None:
        changed = copy.deepcopy(self.registry["installed"])
        changed["pilotApk"]["evidenceSha256NormalizedLf"] = "0" * 64
        self.assertIn("Pilot APK receipt missing or fingerprint mismatch", validate_current_apks(ROOT, changed))

    def test_every_current_fleet_row_requires_the_exact_catalog_package(self) -> None:
        fleet = self.registry["installed"]["fleetApkEvidence"]
        original = read_json(ROOT, fleet["evidence"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "fleet.json"
            for field, value in (("installedPackageSha256", "0" * 64), ("versionCode", True),
                                  ("versionCode", 10300)):
                with self.subTest(field=field):
                    receipt = copy.deepcopy(original)
                    receipt["apk"]["installedDevices"][-1][field] = value
                    path.write_text(json.dumps(receipt), encoding="utf-8")
                    binding = fleet | {"evidence": path.name,
                                       "evidenceSha256NormalizedLf": normalized_hash(path)}
                    self.assertIn("Current APK fleet includes an unverified installed package",
                                  validate_current_apks(root, {"fleetApkEvidence": binding}))

    def test_historical_primary_frames_cannot_be_promoted_to_a_current_direct_route(self) -> None:
        self.registry["directMedia"]["primaryVideoObserved"] = True
        # Use the frozen historical receipt that has no current presentation
        # count, independently of whether today's installation is now observed.
        historical = "docs/audits/2026-10-12/DIRECT-MDNS-INSTALLED-OBSERVATION.json"
        digest = normalized_hash(ROOT / historical)
        self.registry["installed"].update(evidence=historical, evidenceSha256NormalizedLf=digest)
        self.registry["directMedia"].update(currentObservationEvidence=historical,
                                          currentObservationEvidenceSha256NormalizedLf=digest)
        self.assertIn("Historical primary frames cannot prove the current direct-video route",
                      validate_registry(ROOT, self.registry))

    def test_current_installed_receipt_must_exist(self) -> None:
        self.registry["installed"]["evidence"] = "missing-install-receipt.json"
        self.assertIn("Installed observation receipt is missing", validate_registry(ROOT, self.registry))

    def test_current_source_identity_does_not_prove_installation_or_acceptance(self) -> None:
        installed = copy.deepcopy(self.registry["installed"])
        original = read_json(ROOT, installed["evidence"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed["evidence"] = "receipt.json"
            for field in ("runtimeInstalled", "finiteAccepted"):
                with self.subTest(field=field):
                    receipt = copy.deepcopy(original)
                    target = receipt if field == "runtimeInstalled" else receipt["browser"]
                    target[field] = False
                    path = root / installed["evidence"]
                    path.write_text(json.dumps(receipt), encoding="utf-8")
                    installed["evidenceSha256NormalizedLf"] = normalized_hash(path)
                    self.assertIn("Installed observation lacks installed finite acceptance",
                                  validate_installed_receipt(root, installed))

    def test_malformed_current_installed_receipt_reports_an_error(self) -> None:
        installed = copy.deepcopy(self.registry["installed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed["evidence"] = "receipt.json"
            path = root / installed["evidence"]
            for text in ("{", "[]"):
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8")
                    installed["evidenceSha256NormalizedLf"] = normalized_hash(path)
                    self.assertEqual(validate_installed_receipt(root, installed),
                                     ["Installed observation receipt is not valid JSON"])

    def test_legacy_duplicate_does_not_inflate_count(self) -> None:
        self.registry["legacy"]["open"].append("F32")
        self.assertIn("Legacy counts/membership disagree", validate_registry(ROOT, self.registry))

    def test_unmapped_chat_requirement_is_rejected(self) -> None:
        self.registry["chatRequirements"][0]["productItems"] = ["EP-999"]
        self.assertTrue(any("CHAT-01: invalid mapping" in e for e in validate_registry(ROOT, self.registry)))

    def test_omitted_document_is_detected(self) -> None:
        inventory = copy.deepcopy(read_json(ROOT, INVENTORY))
        inventory["documents"].pop()
        self.assertTrue(any("inventory is incomplete" in e for e in validate_inventory(ROOT, self.registry, inventory)))

    def test_link_paths_skip_examples_and_check_encoded_balanced_targets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            (root / "docs" / "has space.md").write_text("ok", encoding="utf-8")
            (root / "docs" / "(contract).md").write_text("ok", encoding="utf-8")
            (root / "docs" / "guide.md").write_text(
                "[space](has%20space.md) [brackets]((contract).md)\n"
                "```md\n[example](absent.md)\n```\n[bad](missing.md)\n",
                encoding="utf-8",
            )
            self.assertEqual(local_link_errors(root, "docs/guide.md"), ["docs/guide.md: missing local link: missing.md"])

    def test_navigation_catalog_and_dated_trials_have_distinct_roles(self) -> None:
        for path in ("README.md", "records/INDEX.md"):
            self.assertEqual(document_role("labs/navigation/" + path, []), "OPERATING_GUIDE")
        receipt = "labs/navigation/records/NAV-20261221-050-status.md"
        self.assertEqual(document_role(receipt, []), "DATED_EVIDENCE")
        self.assertEqual(document_role("labs/other/README.md", []), "SUPPORTING_DOCUMENT")

    def test_history_snapshots_are_not_operating_guides(self) -> None:
        self.assertEqual(document_role("docs/history/README-20261022.md", []), "DATED_EVIDENCE")
        self.assertEqual(document_role("docs/operations/STARTUP.md", []), "OPERATING_GUIDE")

    def test_link_scanner_ignores_inline_code_but_checks_adjacent_links(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "guide.md").write_text(
                "[before](missing-before.md) `[inline](missing-inline.md)` "
                "``code ` [inside](missing-code.md)`` [after](missing-after.md)\n"
                "`unclosed [still checked](missing-real.md)\n",
                encoding="utf-8",
            )
            self.assertEqual(local_link_errors(root, "guide.md"), [
                "guide.md: missing local link: missing-before.md",
                "guide.md: missing local link: missing-after.md",
                "guide.md: missing local link: missing-real.md",
            ])

    def test_link_scanner_accepts_longer_matching_fence_closers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "guide.md").write_text(
                "[before](missing-before.md)\n"
                "```md\n[example](missing-code.md)\n````\n"
                "[between](missing-between.md)\n"
                "~~~~text\n[example](missing-other.md)\n~~~\n"
                "[still code](missing-still-code.md)\n~~~~~\n"
                "[after](missing-after.md)\n",
                encoding="utf-8",
            )
            self.assertEqual(local_link_errors(root, "guide.md"), [
                "guide.md: missing local link: missing-before.md",
                "guide.md: missing local link: missing-between.md",
                "guide.md: missing local link: missing-after.md",
            ])

    def test_active_link_target_must_be_in_git_index(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "guide.md").write_text("[file](generated.json)\n", encoding="utf-8")
            (root / "generated.json").write_text("{}", encoding="utf-8")
            subprocess.run(["git", "add", "guide.md"], cwd=root, check=True)
            registry = {"authoritativeEntrypoints": ["guide.md"]}
            inventory = {"documents": [{"file": "guide.md", "role": "CURRENT_ENTRYPOINT"}],
                         "countsByRole": {"CURRENT_ENTRYPOINT": 1}}
            self.assertIn("guide.md: local link target not in Git index: generated.json",
                          validate_inventory(root, registry, inventory))
            subprocess.run(["git", "add", "generated.json"], cwd=root, check=True)
            self.assertEqual(validate_inventory(root, registry, inventory), [])
            # A file remaining in the worktree after a staged removal is not in the next tree.
            subprocess.run(["git", "rm", "--cached", "-q", "generated.json"], cwd=root, check=True)
            self.assertTrue((root / "generated.json").exists())
            self.assertIn("guide.md: local link target not in Git index: generated.json",
                          validate_inventory(root, registry, inventory))

    def test_project_policy_links_are_checked_but_history_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".github").mkdir()
            (root / "docs" / "history").mkdir(parents=True)
            (root / "SECURITY.md").write_text("[missing](missing.md)\n", encoding="utf-8")
            (root / ".github" / "guide.md").write_text("[local](../untracked.json)\n", encoding="utf-8")
            (root / "docs" / "history" / "snapshot.md").write_text("[old](gone.md)\n", encoding="utf-8")
            (root / "untracked.json").write_text("{}", encoding="utf-8")
            subprocess.run(["git", "add", "SECURITY.md", ".github/guide.md", "docs/history/snapshot.md"],
                           cwd=root, check=True)
            registry = {"authoritativeEntrypoints": []}
            inventory = {
                "documents": [{"file": "SECURITY.md", "role": "PROJECT_POLICY"},
                              {"file": ".github/guide.md", "role": "PROJECT_POLICY"},
                              {"file": "docs/history/snapshot.md", "role": "DATED_EVIDENCE"}],
                "countsByRole": {"PROJECT_POLICY": 2, "DATED_EVIDENCE": 1},
            }
            self.assertCountEqual(validate_inventory(root, registry, inventory), [
                "SECURITY.md: missing local link: missing.md",
                ".github/guide.md: local link target not in Git index: ../untracked.json",
            ])
            (root / "missing.md").write_text("ok", encoding="utf-8")
            subprocess.run(["git", "add", "missing.md", "untracked.json"], cwd=root, check=True)
            # New Markdown must also appear in the inventory.
            inventory["documents"].append({"file": "missing.md", "role": "SUPPORTING_DOCUMENT"})
            inventory["countsByRole"]["SUPPORTING_DOCUMENT"] = 1
            self.assertEqual(validate_inventory(root, registry, inventory), [])

    def test_adr_links_are_checked_without_enforcing_historical_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "docs" / "adr").mkdir(parents=True)
            (root / "docs" / "history").mkdir()
            (root / "docs" / "adr" / "decision.md").write_text(
                "[missing](missing.json) [untracked](untracked.json)\n", encoding="utf-8")
            (root / "docs" / "adr" / "untracked.json").write_text("{}", encoding="utf-8")
            (root / "docs" / "history" / "receipt.md").write_text("[historical](removed.json)\n", encoding="utf-8")
            subprocess.run(["git", "add", "docs/adr/decision.md", "docs/history/receipt.md"], cwd=root, check=True)
            registry = {"authoritativeEntrypoints": []}
            inventory = {
                "documents": [{"file": "docs/adr/decision.md", "role": "ADR"},
                              {"file": "docs/history/receipt.md", "role": "DATED_EVIDENCE"}],
                "countsByRole": {"ADR": 1, "DATED_EVIDENCE": 1},
            }
            self.assertCountEqual(validate_inventory(root, registry, inventory), [
                "docs/adr/decision.md: missing local link: missing.json",
                "docs/adr/decision.md: local link target not in Git index: untracked.json",
            ])
            (root / "docs" / "adr" / "missing.json").write_text("{}", encoding="utf-8")
            subprocess.run(["git", "add", "docs/adr/missing.json", "docs/adr/untracked.json"], cwd=root, check=True)
            self.assertEqual(validate_inventory(root, registry, inventory), [])

    def test_indexed_directory_requires_an_indexed_descendant(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "tracked-dir").mkdir()
            (root / "local-dir").mkdir()
            (root / "tracked-dir" / "file.txt").write_text("tracked", encoding="utf-8")
            (root / "local-dir" / "generated.txt").write_text("local", encoding="utf-8")
            (root / "guide.md").write_text("[root](./) [tracked](tracked-dir/) [local](local-dir/)\n", encoding="utf-8")
            subprocess.run(["git", "add", "guide.md", "tracked-dir/file.txt"], cwd=root, check=True)
            self.assertEqual(local_link_errors(root, "guide.md", git_index_paths(root)), [
                "guide.md: local link target not in Git index: local-dir/",
            ])

    def test_receipt_hash_is_portable_between_windows_and_linux(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / "lf.json", root / "crlf.json"
            first.write_bytes(b'{\n  "accepted": true\n}\n')
            second.write_bytes(first.read_bytes().replace(b"\n", b"\r\n"))
            self.assertEqual(normalized_hash(first), normalized_hash(second))

    def test_human_status_table_cannot_drift_from_registry(self) -> None:
        text = (ROOT / "docs/operations/WORK-STATUS.md").read_text(encoding="utf-8")
        self.assertEqual(validate_status_report(self.registry, text), [])
        wrong = text.replace("| EP-018 | P1 | L | OPEN / PARTIAL |", "| EP-018 | P1 | L | ACCEPTED_RECORDED_SCOPE / ACCEPTED_FINITE |")
        self.assertIn("WORK-STATUS product table disagrees with machine registry", validate_status_report(self.registry, wrong))

    def test_human_chat_scope_cannot_report_trajectory_accepted(self) -> None:
        text = (ROOT / "docs/operations/WORK-STATUS.md").read_text(encoding="utf-8")
        requirement = next(item for item in self.registry["chatRequirements"] if item["id"] == "CHAT-06")
        self.assertEqual(requirement["state"], "PARTIAL")
        heading = "### CHAT-06 · Запись непрерывной траектории жеста\n\n"
        wrong = text.replace(heading + "**PARTIAL**", heading + "**ACCEPTED_FINITE**")
        self.assertNotEqual(wrong, text)
        self.assertIn("CHAT-06: WORK-STATUS requirement state missing or stale", validate_status_report(self.registry, wrong))


if __name__ == "__main__":
    unittest.main()
