"""The leak gate for demo media and docs must actually catch things.

Planted values are assembled at run time so this file does not trip the scan.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "demo"))
import leak_scan  # noqa: E402

AT = "@"


def machine():
    return leak_scan.Blocklist({"os-user": ["zzuser"], "hostname": ["zz-laptop"],
                                "git-name": ["Zed Zimmer"], "git-email": ["zed" + AT + "corp.test-mail.io"]})


class TestBlocklist(unittest.TestCase):
    def assert_caught(self, category, text):
        self.assertIn(category, machine().find(text), text)

    def test_catches_what_identifies_this_machine(self):
        self.assert_caught("os-user", "owner: ZZUser staff")
        self.assert_caught("hostname", "zz-laptop.local ready")
        self.assert_caught("git-name", "Author: Zed Zimmer")

    def test_catches_generic_leaks(self):
        self.assert_caught("home-path", "model at /Use" + "rs/someone/models/x")
        self.assert_caught("home-path", "model at /ho" + "me/someone/x")
        for ip in ("192.168" + ".1.20", "10.0" + ".4.93", "172.16" + ".0.9"):
            self.assert_caught("private-ip", f"http://{ip}:8000/v1")
        self.assert_caught("email-address", "mail bob" + AT + "gmail.com now")
        self.assert_caught("secret-token", "key " + "sk-" + "a1B2c3D4e5F6g7H8")
        self.assert_caught("secret-token", "gh" + "p_" + "a" * 36)
        self.assert_caught("secret-token", "AKIA" + "ABCDEFGHIJKLMNOP")
        self.assert_caught("private-key", "-----BEGIN " + "OPENSSH PRIVATE KEY-----")

    def test_allows_synthetic_and_loopback_values(self):
        clean = ("alex" + AT + "example.com 203.0.113.7 127.0.0.1:8080 0.0.0.0 ~/models/x "
                 "/workspace/demo demo_tok_000000 disk-full task-list build 10472 26.6.1 "
                 "https://github.com/NathanMaine/qwen-mlx-offline.git max_tokens=4096 1.100.64.1")
        self.assertEqual(machine().find(clean), [])

    def test_the_public_repo_address_does_not_excuse_other_uses_of_the_name(self):
        named = leak_scan.Blocklist({"os-user": ["qwen-mlx-offline"]})
        self.assertEqual(named.find("https://github.com/NathanMaine/qwen-mlx-offline.git"), [])
        self.assertIn("os-user", named.find("logged in as qwen-mlx-offline"))

    def test_catches_common_token_formats(self):
        for token in ("hf" + "_" + "a" * 34, "github" + "_pat_" + "A" * 30, "nv" + "api-" + "b" * 32,
                      "xo" + "xb-1234567890-abcdef", "AI" + "za" + "c" * 35, "sk" + "_live_" + "d" * 24,
                      "PASS" + "WORD=hunter2hunter2", '"api' + '_key": "zq81hf72kd9s"'):
            self.assert_caught("secret-token", f"x {token} y")

    def test_catches_addresses_at_the_end_of_a_sentence_and_overlay_networks(self):
        for ip in ("192.168" + ".1.20.", "100.101" + ".2.3", "169.254" + ".10.2", "fd7a" + ":115c:a1e0::1"):
            self.assert_caught("private-ip", f"reach it at {ip}")

    def test_catches_more_secret_names_and_link_local_addresses(self):
        self.assert_caught("secret-token", "AWS_SECRET" + "_ACCESS_KEY=wJalrXUtnFEMI7MDENGbPxRfiCY")
        self.assert_caught("secret-token", "AUTH" + "_TOKEN=zq81hf72kd9s4lm")
        self.assert_caught("private-ip", "on " + "fe80" + "::1c2b:3a4d")

    def test_a_retina_image_name_is_not_an_email(self):
        self.assertEqual(machine().find("assets/logo" + AT + "2x.png"), [])

    def test_catches_local_folders(self):
        self.assert_caught("local-path", "see /var" + "/folders/ab/cd/T/x")
        self.assert_caught("local-path", "see /Vol" + "umes/Disk/models")

    def test_binary_files_are_searched_for_literals(self):
        self.assertIn("os-user", machine().find_bytes(b"\x89PNG\x00tEXt\x00zzuser\x00"))
        self.assertEqual(machine().find_bytes(b"\x00sk-ab\x00\xff" * 50), [])

    def test_command_line_fails_on_a_leak_without_printing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "note.md"
            secret = "sk-" + "Q" * 24
            bad.write_text(f"token {secret}\n")
            r = subprocess.run([sys.executable, str(REPO / "scripts" / "demo" / "leak_scan.py"), tmp],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("secret-token", r.stdout)
            self.assertNotIn(secret, r.stdout + r.stderr)


class TestFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.tmp = Path(self.dir.name)

    def test_one_odd_byte_does_not_switch_the_checks_off(self):
        text = "at /Use" + "rs/someone/x from 192.168" + ".1.20"
        for name, data in (("latin1.txt", text.encode() + b" caf\xe9"),
                           ("nul.txt", text.encode() + b"\x00"),
                           ("utf16.txt", text.encode("utf-16"))):
            (self.tmp / name).write_bytes(data)
            self.assertEqual(machine().find_file(self.tmp / name), ["home-path", "private-ip"], name)

    def test_a_home_path_inside_an_image_is_found(self):
        (self.tmp / "a.png").write_bytes(b"\x89PNG\r\n\x00tEXt\x00/Use" + b"rs/someone/x\x00")
        self.assertEqual(machine().find_file(self.tmp / "a.png"), ["home-path"])

    def test_text_hidden_in_an_image_is_checked_too(self):
        hidden = ("bob" + AT + "gmail.com 192.168" + ".1.20 /Vol" + "umes/Disk/x "
                  "Bear" + "er " + "a1b2" * 8).encode()
        (self.tmp / "a.png").write_bytes(b"\x89PNG\r\n\x00tEXt\x00" + hidden + b"\x00")
        self.assertEqual(machine().find_file(self.tmp / "a.png"),
                         ["email-address", "local-path", "private-ip", "secret-token"])

    def test_a_pdf_gets_the_text_checks(self):
        (self.tmp / "a.pdf").write_bytes(b"%PDF-1.4\nmail bob" + AT.encode() + b"gmail.com\n")
        self.assertEqual(machine().find_file(self.tmp / "a.pdf"), ["email-address"])

    def test_file_and_folder_names_are_checked(self):
        (self.tmp / "zzuser-notes").mkdir()
        (self.tmp / "zzuser-notes" / "a.txt").write_text("nothing here")
        self.assertEqual([c for _, c in leak_scan.scan([self.tmp], machine())[0]], ["os-user"])


if __name__ == "__main__":
    unittest.main()
