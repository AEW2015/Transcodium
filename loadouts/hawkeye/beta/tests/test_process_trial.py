"""Exercise the actual worker barrier with a tiny file-only stub SDK."""
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from subprocess import TimeoutExpired
import unittest
from zipfile import ZipFile
import json

from tools import process_trial as case
from tools import review_process as review


CLI = """
import json
from pathlib import Path
import sys
from .device import Stream

def main(args):
    out=Path(args[2])
    if out.name=='contender.mp4':
        print(json.dumps(dict(error='busy')))
        return 3
    first=int((out.parent/'offset').read_text())
    try:
        stream=Stream()
        stream.first=first
        stream.queue(first,b'data')
        for i in range(135):
            stream.take(first+i)
    except KeyboardInterrupt:
        print(json.dumps(dict(error='interrupted')))
        return 130
    out.write_bytes(b'file fixture')
    print(json.dumps(dict(output=str(out),frames=135,first_sequence=first,
                     next_sequence=first+135,mp4_sha256='HASH')))
    return 0
"""


class OperatorTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.kit=self.root/"sdk.pyz"
        mp4=sha256(b"file fixture").hexdigest()
        with ZipFile(self.kit,"x") as z:
            z.writestr("hawkeye/__init__.py","def paired(): return True\n")
            z.writestr("hawkeye/device.py","class Stream:\n    def queue(self,seq,data): pass\n"
                       "    def take(self,seq): return b'mock frame',seq+1\n")
            z.writestr("hawkeye/cli.py",CLI.replace("HASH",mp4))
        self.sdk=case.digest(self.kit)
        self.api=SimpleNamespace(status=lambda:SimpleNamespace(check=lambda frames:SimpleNamespace(expires=2**35)))
        self.before=case.Snapshot("ready","fixture",0,0,0,False,True,True)
        self.prior=None
        p=patch.object(case,"MP4",mp4)
        p.start()
        self.addCleanup(p.stop)

    def exercise(self,mode,bad=False):
        before=self.before
        first=before.accepted
        folder=self.root/(str(before.opens)+"-"+mode)
        folder.mkdir()
        (folder/"offset").write_text(str(first))
        delta=1 if mode in ["abrupt","cancel"] else 135
        overlap=case.Snapshot("busy",before.session,before.opens+1,first+1,first)
        stopped=case.Snapshot("ready",before.session,before.opens+1,first+delta,
                              first+delta,True,not bad,True)
        states=[before]+([overlap]*2 if mode in case.OVERLAP else [])+[stopped]
        report={"mode":mode,"pass":False}
        with patch.object(case,"snapshot",side_effect=states):
            case.execute(self.api,self.kit,self.sdk,mode,folder,self.prior,report)
        self.assertTrue(report["pass"])
        self.assertTrue((folder/"owner.exit.json").exists())
        self.assertEqual((folder/"owner.mp4").exists(),delta==135)
        if mode in case.OVERLAP:
            self.assertEqual(report["contender"]["exit_code"],3)
        self.before,self.prior=stopped,report

    def test_fresh_workers(self):
        self.exercise("first")
        for mode in case.OVERLAP:
            self.exercise(mode)
            self.exercise("successor")
        self.assertEqual(self.before.opens,7)
        self.assertEqual(self.before.completed,677)

    def _sealed_fixture(self, modes):
        """Preserve actual subprocess output. Add simulated SDK and driver observations."""
        proof = None
        chain = []
        signature = ["boot", 42, self.sdk, "build", "image", "sof", 601]
        session = sha256(json.dumps(signature).encode()).hexdigest()
        self.before = replace(self.before, session=session)
        for mode in modes:
            folder = self.root / (str(self.before.opens)+"-"+mode)
            self.exercise(mode)
            chain.append(folder)
            (folder/"offset").unlink()
            row = self.prior
            labels = {"before":"before", "stopped":"stopped"}
            if mode in case.OVERLAP:
                labels.update({"overlap":"overlapping","after-contender":"overlapping"})
            for label, key in labels.items():
                snap = row[key]
                busy = snap["state"] == "busy"
                st = dict(state=snap["state"], opens=snap["opens"], completed=snap["completed"],
                          remaining=108000-snap["accepted"], link="Gen3 x1", firmware="image",
                          expires=3000, boot_ms=601, address="0000:02:00.0")
                case.save(folder/(label+".sdk.json"), st)
                case.save(folder/(label+".json"), dict(status=st, identity=signature, snapshot=snap,
                          command=6 if busy else 2, refs=int(busy)))
            if row["owner"]["output_published"]:
                file = folder/"owner.stdout"
                ack = b"ACK normal\n" if mode=="normal" else b""
                data = json.loads(file.read_bytes()[len(ack):])
                data.update(source_seconds=4.5045, preflight_seconds=1, pcie_encode_seconds=2,
                            mux_verify_seconds=3, total_seconds=6, host_cpu_seconds=2, encode_fps=67.5)
                file.write_bytes(ack+json.dumps(data).encode())
            row.update(previous=proof, kit=self.sdk,
                       hashes={p.name:case.digest(p) for p in folder.iterdir()})
            case.save(folder/"receipt.json",row)
            proof = case.digest(folder/"receipt.json")
        ref = dict(annex_b_hashes=[sha256(b"mock frame").hexdigest()]*135,
                   annex_b_sha256=sha256(b"mock frame"*135).hexdigest(), output_sha256=case.MP4)
        return [chain, proof, self.sdk, dict(build_id="build",base_id="image",sof_sha256="sof"),
                "boot", 3000, ref]

    def test_offline_review(self):
        args = self._sealed_fixture(["first","normal","successor","cancel","successor","abrupt","successor"])
        with patch.object(review,"MP4",case.MP4):
            result = review.audit(*args)
            self.assertEqual((result["opens"],result["completed"],result["qualified"]),(7,677,False))
            self.assertEqual(result["cases"][0]["api_file_fps"],22.5)
            args[0].pop(2)
            with self.assertRaisesRegex(ValueError,"receipt chain"):
                review.audit(*args)

    def test_offline_review_rejects_inconsistent_receipts(self):
        args = self._sealed_fixture(["first"])
        folder = args[0][0]
        with patch.object(review,"MP4",case.MP4):
            for name, bad, error in [
                ("stopped.json", lambda v:v.replace(b'"command": 2', b'"command": 6'), "bus master"),
                ("frame-14.hevc", lambda v:v+b"x", "invalid frame"),
                ("owner.stdout", lambda v:v.replace(b"67.5",b"68.5"), "API timing"),
                ("owner.exit.json", lambda v:v.replace(b'"exit": 0',b'"exit": 3'), "worker exit"),
            ]:
                p = folder/name
                orig = p.read_bytes()
                self.assertNotEqual(orig,bad(orig))
                p.write_bytes(bad(orig))
                receipt = folder/"receipt.json"
                old = receipt.read_bytes()
                row = json.loads(old)
                row["hashes"][name] = case.digest(p)
                receipt.write_text(json.dumps(row))
                args[1] = case.digest(receipt)
                with self.assertRaisesRegex(ValueError,error):
                    review.audit(*args)
                p.write_bytes(orig)
                receipt.write_bytes(old)

    def test_crash_residue_and_stderr(self):
        args = self._sealed_fixture(["first","abrupt"])
        folder = args[0][-1]
        stage = folder/".hawkeye-example"
        stage.mkdir()
        (stage/"video.hevc").touch()
        log = folder/"owner.stderr"
        log.write_bytes(b"inspect warning\n")
        receipt = folder/"receipt.json"
        row = json.loads(receipt.read_bytes())
        row["hashes"][log.name] = case.digest(log)
        receipt.write_text(json.dumps(row))
        args[1] = case.digest(receipt)
        with patch.object(review,"MP4",case.MP4):
            result = review.audit(*args)
            self.assertTrue(result["stderr_review_required"])
            self.assertEqual(result["cases"][-1]["stderr"]["owner"]["sha256"],case.digest(log))
            (stage/"video.hevc").write_bytes(b"unexpected output")
            with self.assertRaisesRegex(ValueError,"crash leftovers"):
                review.audit(*args)

    def test_hold_on_unconfirmed_release(self):
        self.exercise("first")
        with self.assertRaisesRegex(ValueError,"incomplete retirement"):
            self.exercise("normal",bad=True)

    def test_no_replay_or_skipped_review(self):
        self.exercise("first")
        for mode, before in [("first",self.before),("successor",self.before),
                             ("normal",replace(self.before,session="different"))]:
            with self.assertRaises(ValueError):
                case.admission(mode,before,self.prior)
        self.exercise("cancel")
        with self.assertRaises(ValueError):
            case.admission("abrupt",self.before,self.prior)

    def test_reject_unproven_predecessor_before_open(self):
        self.exercise("first")
        self.exercise("cancel")
        self.prior["contender"]["result"]="driver"
        report={"mode":"successor","pass":False}
        with patch.object(case,"snapshot",return_value=self.before), patch.object(case,"start") as start:
            with self.assertRaisesRegex(ValueError,"explicit Busy"):
                case.execute(self.api,self.kit,self.sdk,"successor",self.root,self.prior,report)
            start.assert_not_called()

    def test_timeout_without_ack_cannot_pass_as_cancel(self):
        worker=Mock(returncode=130,pid=78)
        worker.communicate.return_value=(b'{"error":"interrupted"}',None)
        with self.assertRaisesRegex(ValueError,"acknowledgment"):
            case.finish(worker,self.root,"owner","cancel",self.before)
        self.assertTrue((self.root/"owner.exit.json").exists())

    def test_unresolved_owner_does_not_get_a_late_signal(self):
        worker=Mock(pid=78)
        worker.poll.return_value=None
        worker.communicate.side_effect=TimeoutExpired("owner",100,output=b"incomplete")
        with self.assertRaises(TimeoutExpired):
            case.finish(worker,self.root,"owner","abrupt",self.before)
        worker.kill.assert_not_called()
        self.assertTrue((self.root/"owner.timeout.json").exists())
        self.assertEqual((self.root/"owner.incomplete").read_bytes(),b"incomplete")

    def test_timeout_never_waits_on_driver_status(self):
        worker=Mock(pid=79)
        worker.poll.return_value=None
        worker.communicate.side_effect=TimeoutExpired("owner",100)
        report={"pass":False,"mode":"first"}
        with patch.object(case,"snapshot",return_value=self.before) as observe, \
             patch.object(case,"start",return_value=worker):
            with self.assertRaisesRegex(RuntimeError,"unverified after unresolved wait"):
                case.execute(self.api,self.kit,self.sdk,"first",self.root,None,report)
            observe.assert_called_once()
        self.assertFalse(report["pass"])
