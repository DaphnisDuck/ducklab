"""Tests for workstation/ducklab-tool-stage: its real checks and files against synthetic vendor feeds.

Only the outside is replaced: the one function that opens an address, the clock, the paths, and ssh and gpg as stubs on
PATH. The feeds have the shape of the vendors' own. Nothing is downloaded.
"""

import contextlib
import hashlib
import http.client
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT / "workstation/ducklab-tool-stage"
GUEST_TOOLS = ROOT / "guest/maintenance/ducklab-tools"
PRIMARY = "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"
CLAUDE = "https://downloads.claude.ai/claude-code-releases"
ASSETS = "https://release-assets.githubusercontent.com/x"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(members):
    """A .tar.gz of {name: bytes}, or of ready TarInfo entries."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in members:
            info = name if isinstance(name, tarfile.TarInfo) else tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def odd(name, kind, target=""):
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, target
    return info


class Response(io.BytesIO):
    def __init__(self, status, data=b"", headers=()):
        super().__init__(data)
        self.status, self.headers = status, dict(headers)


class StageTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, sys, "dont_write_bytecode", sys.dont_write_bytecode)
        sys.dont_write_bytecode = True
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-stage-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        loader = SourceFileLoader("ducklab_tool_stage", str(STAGE))
        self.stage = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(self.stage)
        self.web, self.asked = {}, []
        self.cache, self.state = self.root / "cache", self.root / "state"
        self.at(2026, 12, 27, 0, 30)
        config = self.root / "maintenance.json"
        config.write_text(json.dumps(dict(schema="ducklab.maintenance-host.v1", admin_alias="guest-admin", guest_alias="guest",
                                          relay_ensure=[], relay_restart=[])))
        config.chmod(0o600)
        for target, name, value in ((self.stage, "CACHE", self.cache), (self.stage, "STATE", self.state),
                                    (self.stage, "request", self.request), (self.stage, "now", lambda: self.clock),
                                    (self.stage, "free_bytes", lambda: 2 ** 40), (self.stage.host, "CONFIG", config)):
            self.assertTrue(hasattr(target, name), name)
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.stubs, self.home = self.root / "stubs", self.root / "guest"
        self.stubs.mkdir()
        self.home.mkdir()
        self.libexec = self.root / "libexec"  # the guest's own programs, as installed there
        self.libexec.mkdir()
        for program in (ROOT / "bin/ducklab-health", GUEST_TOOLS):
            shutil.copy(program, self.libexec)
        path = mock.patch.dict(os.environ, PATH=f"{self.stubs}:{os.environ['PATH']}")
        path.start()
        self.addCleanup(path.stop)
        self.installed()
        self.gpg()
        self.claude("2.1.352")
        self.github("openai/codex", "rust-v0.179.0", {})
        self.github("herdrdev/herdr", "v0.9.5", {})
        self.github("charmbracelet/glow", "v3.1.0", {})
        self.github("mattpocock/skills", "v1.3.1", {})
        self.go("1.27.4")

    def at(self, *when):
        self.clock = datetime(*when, tzinfo=ZoneInfo("America/Chicago")).timestamp()

    def request(self, url):
        self.asked.append(url)
        answer = self.web.get(url)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return Response(answer[0], headers=[("Location", answer[1])])
        return Response(200, answer) if answer is not None else Response(404)

    def stub(self, name, text):
        (self.stubs / name).write_text(text)
        (self.stubs / name).chmod(0o755)

    def installed(self, **versions):
        """What the guest answers over ssh; its shell runs everything else for real in a throwaway home."""
        known = dict(claude="2.1.355", codex="0.179.0", glow="3.1.0", go="1.27.4", herdr="0.9.5")
        skills = versions.pop("skills", [dict(version="1.3.2", commit="a" * 40)])
        answer = json.dumps(dict(schema="ducklab.tools-installed.v1", versions={**known, **versions}, skills=skills))
        self.guest_says(answer)

    def guest_says(self, answer, status=0):
        (self.root / "answer").write_text(answer)
        self.stub("ssh", f'#!/bin/sh\nfor last; do :; done\necho "$@" >> "{self.root}/ssh.log"\n[ {status} = 0 ] || exit {status}\n'
                         f'case "$last" in *"ducklab-tools installed") cat "{self.root}/answer";; '
                         f'*) last=$(printf "%s\\n" "$last" | sed "s|/usr/local/libexec/ducklab/|{self.libexec}/|"); '
                         f'HOME="{self.home}" exec sh -c "$last";; esac\n')

    def gpg(self, primary=PRIMARY, status="GOODSIG", exit_status=0):
        """Answers like gpg. The real one is used by RealGpgTest where it is installed."""
        self.stub("gpg", f'#!/bin/sh\ncase "$*" in *--import-options*) echo "pub:-:4096:1:X:1:::-:::scESC::::::23::0:"; '
                         f'echo "fpr:::::::::{primary}:"; echo "sub:-:4096:1:Y:1::::::s::::::23:"; echo "fpr:::::::::{"B" * 40}:";; '
                         f'*--verify*) echo "[GNUPG:] {status} X"; echo "[GNUPG:] VALIDSIG {"B" * 40} 2026-12-01 1 0 4 0 1 10 00 {primary}"; '
                         f'exit {exit_status};; esac\n')

    def claude(self, version, data=b"claude", **changes):
        self.web[f"{CLAUDE}/stable"] = version.encode()
        self.web["https://downloads.claude.ai/keys/claude-code.asc"] = b"key"
        manifest = dict(version=version, platforms={"linux-x64": dict(checksum=sha(data), size=len(data))}, **changes)
        self.web[f"{CLAUDE}/{version}/manifest.json"] = json.dumps(manifest).encode()
        self.web[f"{CLAUDE}/{version}/manifest.json.sig"] = b"signature"
        self.web[f"{CLAUDE}/{version}/linux-x64/claude"] = data

    def github(self, repo, tag, assets, **changes):
        rows = []
        for name, data in assets.items():
            url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
            rows.append(dict(name=name, size=len(data), digest=f"sha256:{sha(data)}", state="uploaded", browser_download_url=url))
            self.web[url] = (302, f"{ASSETS}/{name}?token=t")
            self.web[f"{ASSETS}/{name}?token=t"] = data
        document = {**dict(tag_name=tag, draft=False, prerelease=False, assets=rows), **changes}
        self.web[f"https://api.github.com/repos/{repo}/releases/latest"] = json.dumps(document).encode()

    def glow(self, version, members=None, **changes):
        data = archive([(f"glow_{version}_Linux_x86_64/README.md", b"x"), (f"glow_{version}_Linux_x86_64/glow", b"glow " + version.encode())]
                       if members is None else members)
        self.github("charmbracelet/glow", f"v{version}", {f"glow_{version}_Linux_x86_64.tar.gz": data}, **changes)

    def codex(self, version, package=None, extra=()):
        target = "x86_64-unknown-linux-musl"
        self.github("openai/codex", f"rust-v{version}", {
            f"codex-{target}.tar.gz": archive([(f"codex-{target}", b"codex")]),
            f"codex-app-server-package-{target}.tar.gz": archive([
                ("bin/codex-app-server", b"not wanted"), ("bin/codex-code-mode-host", b"host"), ("codex-resources/bwrap", b"bwrap"),
                ("codex-package.json", json.dumps(dict(version=package or version)).encode()), *extra])})

    def go(self, version, data=b"go archive"):
        file = f"go{version}.linux-amd64.tar.gz"
        rows = [dict(version="go1.99rc1", stable=False, files=[]), dict(version=f"go{version}", stable=True, files=[
            dict(filename=file, os="linux", arch="amd64", kind="archive", sha256=sha(data), size=len(data), version=f"go{version}")])]
        self.web["https://go.dev/dl/?mode=json"] = json.dumps(rows).encode()
        self.web[f"https://go.dev/dl/{file}"] = (302, f"https://dl.google.com/go/{file}")
        self.web[f"https://dl.google.com/go/{file}"] = data

    def run_it(self, *arguments):
        with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            self.code = self.stage.main(list(arguments))
        return output.getvalue()

    def discover(self):
        self.asked.clear()
        self.run_it("discover")
        return {name: (row["outcome"], row["reason"]) for name, row in self.catalog()["checked"].items()}

    def catalog(self):
        return json.loads((self.state / "catalog.json").read_text())

    def status(self):
        return json.loads(self.run_it("status"))

    def staged(self):
        return sorted(str(path.relative_to(self.cache)) for path in self.cache.rglob("*") if path.is_file())


class DiscoverTest(StageTest):
    def test_nothing_newer_is_neither_downloaded_nor_a_candidate(self):
        found = self.discover()  # Claude's stable version is older than the installed one
        self.assertEqual(found["claude"], ("current", "not-newer"))
        self.assertEqual({outcome for outcome, _ in found.values()}, {"current"})
        self.assertEqual(self.staged(), [])
        self.assertFalse([url for url in self.asked if "download/" in url or url.endswith("/claude")])
        self.assertEqual((self.code, self.status()["candidates"]), (0, []))

    def test_every_newer_stable_version_is_staged_verified_and_waits_for_whoever_may_decide(self):
        self.claude("2.1.360")
        self.codex("0.180.0")
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"herdr"})
        self.glow("3.2.0")
        self.go("1.27.5")
        self.assertEqual({outcome for name, (outcome, _) in self.discover().items() if name != "skills"}, {"staged"})
        self.assertEqual(self.staged(), ["claude-2.1.360/claude", "codex-0.180.0/codex", "codex-0.180.0/codex-code-mode-host",
                                         "codex-0.180.0/codex-resources/bwrap", "glow-3.2.0/glow",
                                         "go-1.27.5/go1.27.5.linux-amd64.tar.gz", "herdr-0.9.6/herdr"])
        tools = self.catalog()["tools"]
        self.assertEqual(tools["codex"]["files"], {"codex": sha(b"codex"), "codex-code-mode-host": sha(b"host"),
                                                   "codex-resources/bwrap": sha(b"bwrap")})
        self.run_it("deliver")
        self.assertEqual(len(self.status()["candidates"]), 4, "Glow needs nobody")
        shown = self.run_it("show")
        for text in ("claude 2.1.360", sha(b"claude"), "glow 3.2.0"):
            self.assertIn(text, shown)

    def test_glows_program_may_be_at_the_top_of_its_archive_but_not_there_twice(self):
        self.glow("3.2.0", [("./glow", b"glow"), ("glow_3.2.0_Linux_x86_64/glow", b"other")])
        self.assertEqual(self.discover()["glow"], ("failed", "archive"))
        self.glow("3.2.0", [("./glow", b"glow")])
        self.assertEqual(self.discover()["glow"], ("staged", ""))

    def test_a_week_is_checked_once_and_a_failed_source_again_the_next_night(self):
        self.glow("3.2.0")
        self.web["https://go.dev/dl/?mode=json"] = OSError("no network")
        self.assertEqual(self.discover()["go"][0], "failed")
        self.go("1.27.5")
        self.at(2026, 12, 28, 0, 30)
        self.assertEqual(self.discover()["go"][0], "staged")
        self.assertTrue(all("go.dev" in url or "google" in url for url in self.asked), "the others are done")
        self.at(2027, 1, 3, 0, 30)
        self.assertEqual(self.discover()["glow"], ("staged", "already"))
        self.assertFalse([url for url in self.asked if "download/" in url], "the same files are not downloaded twice")

    def test_the_same_candidate_keeps_its_identity_and_replaced_or_withdrawn_files_do_not(self):
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"herdr"})
        self.discover()
        self.run_it("deliver")
        first = self.status()["candidates"]
        self.at(2027, 1, 3, 0, 30)
        self.discover()
        self.run_it("deliver")
        self.assertEqual(self.status()["candidates"], first)
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"other"})
        self.at(2027, 1, 10, 0, 30)
        self.discover()
        self.run_it("deliver")
        self.assertEqual((len(first), len(set(first + self.status()["candidates"]))), (1, 2))
        self.github("herdrdev/herdr", "v0.9.5", {})
        self.at(2027, 1, 17, 0, 30)
        self.discover()
        self.run_it("deliver")
        self.assertEqual((self.status()["candidates"], self.staged()), ([], []))

    def test_only_the_latest_version_of_a_tool_stays_and_damaged_files_are_staged_again(self):
        self.glow("3.2.0")
        self.discover()
        (self.cache / "glow-3.2.0/glow").write_text("damaged")
        self.at(2027, 1, 3, 0, 30)
        self.assertEqual(self.discover()["glow"], ("staged", ""))
        self.glow("3.3.0")
        self.at(2027, 1, 10, 0, 30)
        self.discover()
        self.assertEqual(self.staged(), ["glow-3.3.0/glow"])

    def test_a_candidate_ends_once_the_guest_has_it(self):
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"herdr"})
        self.discover()
        self.installed(herdr="0.9.6")
        self.at(2026, 12, 28, 0, 30)
        self.discover()
        self.assertEqual(self.status()["candidates"], [])

    def test_the_last_known_versions_serve_while_the_guest_is_down_for_its_backup(self):
        self.discover()
        self.guest_says("", 255)
        self.glow("3.2.0")
        self.at(2027, 1, 3, 0, 30)
        self.assertEqual(self.discover()["glow"][0], "staged")

    def test_without_ever_an_answer_from_the_guest_nothing_is_downloaded(self):
        good = json.loads((self.root / "answer").read_text())
        for answer in ("", "[]", json.dumps(dict(good, extra=1)), json.dumps(dict(good, versions=dict(good["versions"], glow="$(x)"))),
                       json.dumps(dict(good, skills=[dict(version="1.3.2", commit="--upload-pack=x")])), "x" * 100_000):
            with self.subTest(answer=answer[:60]):
                self.guest_says(answer)
                self.assertEqual(set(self.discover().values()), {("failed", "guest-unknown")})
                self.assertEqual((self.asked, self.code), ([], 1))

    def test_a_tool_the_guest_does_not_have_is_not_looked_for(self):
        self.installed(herdr=None)
        self.assertEqual(self.discover()["herdr"], ("current", "not-installed"))

    def test_a_source_that_keeps_failing_or_a_timer_that_stopped_is_reported(self):
        self.web["https://go.dev/dl/?mode=json"] = OSError()
        for day, failing in ((27, 0), (28, 0), (30, 1), (31, 1)):
            self.at(2026, 12, day, 0, 30)
            self.discover()
            self.assertEqual(self.status()["failing"], failing)
        self.go("1.27.4")
        self.at(2027, 1, 1, 0, 30)
        self.discover()
        self.assertEqual(self.status()["failing"], 0)
        self.at(2027, 1, 5, 0, 30)
        self.assertEqual(self.status()["failing"], 6)


class IntegrityTest(StageTest):
    def refused(self, name, reason):
        self.assertEqual(self.discover()[name], ("failed", reason))
        self.assertEqual(self.staged(), [])
        self.assertNotIn(name, self.catalog()["tools"])
        self.assertEqual(self.code, 1)

    def test_a_release_without_usable_official_integrity_is_not_staged(self):
        url = "https://api.github.com/repos/charmbracelet/glow/releases/latest"
        self.glow("3.2.0")
        good = json.loads(self.web[url])
        asset = good["assets"][0]
        for change, reason in ((dict(assets=[dict(asset, digest=None)]), "no-digest"), (dict(assets=[]), "no-asset"),
                               (dict(assets=[asset, asset]), "no-asset"), (dict(prerelease=True), "not-stable"), (dict(draft=True), "not-stable"),
                               (dict(tag_name="nightly"), "version"), (dict(assets=[dict(asset, digest="sha256:" + "0" * 64)]), "digest"),
                               (dict(assets=[dict(asset, size=10 ** 10)]), "too-large"), (dict(assets=[dict(asset, size=5)]), "size"),
                               (dict(assets=[dict(asset, browser_download_url="https://github.com/evil/glow/x")]), "address")):
            with self.subTest(change=change):
                self.web[url] = json.dumps({**good, **change}).encode()
                self.refused("glow", reason)

    def test_only_the_vendors_own_https_hosts_are_followed(self):
        for location in ("http://release-assets.githubusercontent.com/x", "https://evil.example/x", "https://github.com@evil.example/x",
                         "https://release-assets.githubusercontent.com:8443/x", "file:///etc/passwd"):
            with self.subTest(location=location):
                self.glow("3.2.0")
                self.web["https://github.com/charmbracelet/glow/releases/download/v3.2.0/glow_3.2.0_Linux_x86_64.tar.gz"] = (302, location)
                self.refused("glow", "address")
                self.assertNotIn(location, self.asked)
        self.at(2027, 1, 3, 0, 30)
        self.web["https://go.dev/dl/?mode=json"] = (302, "https://go.dev/dl/?mode=json")
        self.refused("go", "redirects")

    def test_an_archive_with_any_odd_member_is_refused_as_a_whole(self):
        glow = ("glow_3.2.0_Linux_x86_64/glow", b"glow")
        for members, reason in (([glow, (odd("link", tarfile.SYMTYPE, "/etc/passwd"), b"")], "archive-member"),
                                ([glow, (odd("hard", tarfile.LNKTYPE, "glow"), b"")], "archive-member"),
                                ([glow, (odd("pipe", tarfile.FIFOTYPE), b"")], "archive-member"), ([glow, ("../glow", b"x")], "archive-member"),
                                ([glow, ("/glow", b"x")], "archive-member"), ([glow, glow], "archive-member"),
                                ([("elsewhere/glow", b"x")], "archive-files"), ([], "archive-files")):
            with self.subTest(members=[getattr(name, "name", name) for name, _ in members]):
                self.glow("3.2.0", members)
                self.refused("glow", reason)
        self.assertFalse((self.root / "glow").exists())

    def test_a_file_name_that_a_shell_could_misread_is_refused(self):
        for name in ("codex-resources/a b", "codex-resources/$(x)", "codex-resources/'", "codex-resources/-r"):
            with self.subTest(name=name):
                self.codex("0.180.0", extra=[(name, b"x")])
                self.refused("codex", "archive-files")

    def test_an_archive_that_unpacks_to_too_much_or_is_damaged_is_refused(self):
        with mock.patch.object(self.stage, "UNPACKED_BYTES", 10 ** 5):
            self.glow("3.2.0", [("glow_3.2.0_Linux_x86_64/glow", b"\0" * 10 ** 6)])
            self.refused("glow", "too-large")
        self.github("charmbracelet/glow", "v3.2.0", {"glow_3.2.0_Linux_x86_64.tar.gz": b"not an archive"})
        self.refused("glow", "archive")

    def test_codex_helpers_must_be_of_the_same_version(self):
        self.codex("0.180.0", package="0.179.0")
        self.refused("codex", "version")
        self.codex("0.180.0", extra=[("codex-resources/a/../../x", b"x")])
        self.refused("codex", "archive-member")

    def test_claude_needs_the_pinned_signature_on_its_manifest_and_the_manifests_checksum(self):
        self.claude("2.1.360")
        for stub in (dict(primary="C" * 40), dict(exit_status=1), dict(status="EXPKEYSIG"), dict(status="REVKEYSIG"), dict(status="BADSIG")):
            with self.subTest(stub=stub):
                self.gpg(**stub)
                self.refused("claude", "signature")
        self.gpg()
        self.web[f"{CLAUDE}/2.1.360/linux-x64/claude"] = b"CLAUDE"
        self.refused("claude", "digest")
        self.claude("2.1.360", data=b"claude")
        self.web[f"{CLAUDE}/stable"] = b"2.1.361"
        self.refused("claude", "http-404")
        self.web[f"{CLAUDE}/2.1.361/manifest.json"] = self.web[f"{CLAUDE}/2.1.360/manifest.json"]
        self.web[f"{CLAUDE}/2.1.361/manifest.json.sig"] = b"signature"
        self.refused("claude", "version")
        (self.stubs / "gpg").unlink()
        self.claude("2.1.360")
        with mock.patch.dict(os.environ, PATH=str(self.stubs)):
            self.assertEqual(self.discover()["claude"], ("failed", "signature"))

    def test_little_disk_space_stops_before_the_download(self):
        self.glow("3.2.0")
        with mock.patch.object(self.stage, "free_bytes", lambda: 2 ** 30):
            self.refused("glow", "disk-space")

    def test_one_bad_source_does_not_stop_the_others(self):
        self.web[f"{CLAUDE}/stable"] = b"<html>"
        self.glow("3.2.0")
        found = self.discover()
        self.assertEqual((found["claude"], found["glow"][0]), (("failed", "version"), "staged"))

    @unittest.skipUnless(shutil.which("gpg"), "no gpg here")
    def test_the_real_gpg_accepts_only_the_pinned_key(self):
        (self.stubs / "gpg").unlink()
        home = self.root / "gnupg"
        home.mkdir(mode=0o700)
        run = lambda *arguments: subprocess.run(["gpg", "--homedir", str(home), "--batch", *arguments], capture_output=True, check=True).stdout
        run("--passphrase", "", "--quick-gen-key", "test@example.invalid", "ed25519", "sign")
        primary = next(line.split(":")[9] for line in run("--with-colons", "--list-keys").decode().splitlines() if line.startswith("fpr"))
        self.claude("2.1.360")
        self.web["https://downloads.claude.ai/keys/claude-code.asc"] = run("--armor", "--export")
        (self.root / "manifest").write_bytes(self.web[f"{CLAUDE}/2.1.360/manifest.json"])
        self.web[f"{CLAUDE}/2.1.360/manifest.json.sig"] = run("--detach-sign", "-o", "-", str(self.root / "manifest"))
        self.refused("claude", "signature")
        with mock.patch.object(self.stage, "CLAUDE_KEY", primary):
            self.assertEqual(self.discover()["claude"][0], "staged")


class SkillsTest(StageTest):
    def setUp(self):
        super().setUp()
        self.origin = self.root / "origin"
        self.git("init", "-q", "-b", "main", str(self.origin), cwd=self.root)
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        self.old = self.commit("Be careful.")
        self.new = self.commit("Be bold.")
        self.git("tag", "-a", "-m", "v1.3.3", "v1.3.3")
        self.tag = self.git("rev-parse", "v1.3.3")
        self.installed(skills=[dict(version="1.3.2", commit=self.old)])
        self.github("mattpocock/skills", "v1.3.3", {})
        self.pin(self.tag)
        for name, value in (("SKILLS_URL", f"file://{self.origin}"), ("GIT_PROTOCOL", "file")):
            patch = mock.patch.object(self.stage, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def git(self, *arguments, cwd=None):
        env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", **{
            f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "x"), ("EMAIL", "x@example.invalid"))})
        return subprocess.run(["git", *arguments], cwd=cwd or self.origin, env=env, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, text):
        (self.origin / "SKILL.md").write_text(text + "\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", text)
        return self.git("rev-parse", "HEAD")

    def pin(self, sha1):
        self.web["https://api.github.com/repos/mattpocock/skills/git/ref/tags/v1.3.3"] = json.dumps(
            dict(ref="refs/tags/v1.3.3", object=dict(sha=sha1, type="tag"))).encode()

    def test_a_newer_release_is_pinned_by_commit_and_tree_and_staged_as_a_diff_to_review(self):
        self.assertEqual(self.discover()["skills"], ("staged", ""))
        entry = self.catalog()["tools"]["skills"]
        self.assertEqual(entry["integrity"], {"commit": self.new, "tree": self.git("rev-parse", f"{self.new}^{{tree}}")})
        folder = self.cache / "skills-1.3.3"
        self.assertEqual({path.name for path in folder.iterdir()}, {f"changes-from-{self.old}.patch", "source.tar"})
        patch = (folder / f"changes-from-{self.old}.patch").read_text()
        self.assertIn("-Be careful.\n+Be bold.", patch)
        self.assertEqual(len(self.status()["candidates"]), 1)
        self.assertNotIn('"skills"', self.run_it("show"), "there is nothing to approve in tools.json")

    def test_a_tag_that_is_not_the_pinned_object_is_refused(self):
        self.pin("f" * 40)
        self.assertEqual(self.discover()["skills"], ("failed", "moved"))
        self.assertEqual(self.staged(), [])

    def test_the_installed_commit_of_the_newest_release_is_not_news(self):
        self.installed(skills=[dict(version="1.3.3", commit=self.new)])
        self.assertEqual(self.discover()["skills"], ("current", "not-newer"))
        self.installed(skills=[dict(version="1.3.4", commit=self.old)])
        self.at(2027, 1, 3, 0, 30)
        self.assertEqual(self.discover()["skills"], ("current", "not-newer"), "an older release")
        self.assertEqual((self.staged(), self.status()["candidates"]), ([], []))

    def test_the_installed_version_from_another_commit_is_staged_for_review(self):
        self.installed(skills=[dict(version="1.3.3", commit=self.old)])
        self.assertEqual(self.discover()["skills"], ("staged", ""))
        self.assertIn(f"skills-1.3.3/changes-from-{self.old}.patch", self.staged())
        self.assertEqual(len(self.status()["candidates"]), 1)
        self.assertIn("skills 1.3.3", self.run_it("show"))
        self.installed(skills=[dict(version="1.3.3", commit=self.new)])  # reviewed and installed
        self.at(2027, 1, 3, 0, 30)
        self.assertEqual(self.discover()["skills"], ("current", "not-newer"))
        self.assertEqual(self.status()["candidates"], [])

    def test_an_installed_commit_that_upstream_no_longer_has_leaves_the_source_to_review(self):
        gone = "e" * 40
        self.installed(skills=[dict(version="1.3.2", commit=gone), dict(version="1.3.1", commit=self.old)])
        self.assertEqual(self.discover()["skills"], ("staged", ""))
        self.assertEqual({path.name for path in (self.cache / "skills-1.3.3").iterdir()},
                         {"source.tar", f"no-changes-from-{gone}.txt", f"changes-from-{self.old}.patch"})
        self.assertEqual(len(self.status()["candidates"]), 1)

    def test_a_source_that_fails_between_two_fetches_is_asked_again(self):
        real = self.stage.git

        def git(repo, *arguments, **more):
            if self.old in arguments and "fetch" in arguments:
                arguments = [str(self.root / "nowhere") if word.startswith("file://") else word for word in arguments]
            return real(repo, *arguments, **more)
        with mock.patch.object(self.stage, "git", git):
            self.assertEqual(self.discover()["skills"], ("failed", "git"))
        self.assertEqual(self.staged(), [])
        self.at(2026, 12, 28, 0, 30)
        self.assertEqual(self.discover()["skills"], ("staged", ""))


class SlowServerTest(StageTest):
    """A real answer over a real socket on this machine, from a server that never quite finishes."""

    def serve(self, *parts, pause=0.0):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)

        def send():
            with theirs, contextlib.suppress(OSError):
                for part in parts:
                    theirs.sendall(part)
                    time.sleep(pause)
        thread = threading.Thread(target=send)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(ours.shutdown, socket.SHUT_RDWR)
        response = http.client.HTTPResponse(ours)
        response.begin()
        return response

    def read(self, response, seconds):
        with mock.patch.object(self.stage, "opened", lambda url, hosts: response):
            return b"".join(self.stage.pieces("https://x", {"x"}, 1000, seconds))

    def test_a_dripping_answer_is_cut_at_its_limit(self):
        head = b"HTTP/1.1 200 OK\r\nContent-Length: 200\r\n\r\n"
        began = time.monotonic()
        with self.assertRaisesRegex(self.stage.Unusable, "too-slow"):
            self.read(self.serve(head, *[b"x"] * 200, pause=0.05), 0.5)
        self.assertLess(time.monotonic() - began, 3)

    def test_an_answer_that_ends_early_is_a_failure_of_that_vendor_only(self):
        for head, body in ((b"Content-Length: 9", b"2.1"), (b"Transfer-Encoding: chunked", b"9\r\n2.1")):
            with self.subTest(head=head), self.assertRaises((self.stage.Unusable, *self.stage.FAILURES)):
                self.read(self.serve(b"HTTP/1.1 200 OK\r\n" + head + b"\r\n\r\n" + body), 5)
        self.assertEqual(self.read(self.serve(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n2.1"), 5), b"2.1")
        self.web[f"{CLAUDE}/stable"] = http.client.IncompleteRead(b"")
        found = self.discover()
        self.assertEqual((found["claude"][0], found["skills"][0]), ("failed", "current"))


class HandOverTest(StageTest):
    def setUp(self):
        super().setUp()
        self.incoming = self.home / "incoming/ducklab-tools"

    def held(self):
        """What lies in the guest account's folder, without the stager's own lock file."""
        return {str(path.relative_to(self.incoming)): path.read_bytes() for path in self.incoming.rglob("*")
                if path.is_file() and path.name != ".ducklab-tool-stage.lock"}

    def last(self):
        row = json.loads((self.state / "receipts.jsonl").read_text().splitlines()[-1])
        return row["tool"], row["version"], row["outcome"]

    def test_glow_is_handed_over_and_offered_by_digest(self):
        self.glow("3.2.0")
        self.discover()
        for outcome in ("handed-over", "present"):
            self.assertEqual(self.run_it("offer"), f"glow 3.2.0 {sha(b'glow 3.2.0')}\n")
            self.assertEqual(self.held(), {"glow-3.2.0/glow": b"glow 3.2.0"})
            self.assertEqual(self.last(), ("glow", "3.2.0", outcome))
        self.assertTrue(os.access(self.incoming / "glow-3.2.0/glow", os.X_OK))

    def test_only_a_check_of_this_week_can_say_that_there_is_nothing_or_offer_something(self):
        self.assertEqual(self.run_it("offer"), "", "never checked")
        self.discover()
        self.assertEqual(self.run_it("offer"), "none 2026-12-27\n")
        self.at(2027, 1, 2, 4, 0)
        self.assertEqual(self.run_it("offer"), "none 2026-12-27\n", "still the same week")
        self.at(2027, 1, 3, 4, 0)
        self.assertEqual(self.run_it("offer"), "", "the timer has not run this week")
        self.web["https://api.github.com/repos/charmbracelet/glow/releases/latest"] = OSError()
        self.discover()
        self.assertEqual(self.run_it("offer"), "", "the vendor could not be reached")
        self.glow("3.2.0")
        self.at(2027, 1, 4, 0, 30)
        self.discover()
        self.assertEqual(self.run_it("offer").split()[0], "glow")
        self.at(2027, 1, 10, 4, 0)
        self.assertEqual(self.run_it("offer"), "", "last week's version is not this week's answer")

    def test_without_an_answer_from_the_guest_there_is_no_statement(self):
        self.guest_says("", 255)
        self.discover()
        self.assertEqual(self.run_it("offer"), "")

    def test_files_that_changed_here_are_not_offered_and_are_staged_again_the_next_night(self):
        self.glow("3.2.0")
        self.discover()
        (self.cache / "glow-3.2.0/glow").write_bytes(b"changed")
        self.assertEqual(self.run_it("offer"), "")
        self.assertFalse(self.incoming.exists())
        self.at(2026, 12, 28, 0, 30)
        self.discover()
        self.assertEqual(self.run_it("offer").split()[0], "glow")

    def test_a_failed_hand_over_is_still_offered_so_that_the_guest_waits_for_it(self):
        self.glow("3.2.0")
        self.discover()
        self.guest_says("", 255)
        self.assertEqual(self.run_it("offer").split()[0], "glow")
        self.assertEqual(self.last(), ("glow", "3.2.0", "failed"))

    def test_a_folder_with_other_content_is_reported_every_time_and_never_touched(self):
        self.codex("0.180.0")
        self.discover()
        good = {"codex": b"codex", "codex-code-mode-host": b"host", "codex-resources/bwrap": b"bwrap"}
        folder = self.incoming / "codex-0.180.0"

        def lay(files, mode=0o755):
            shutil.rmtree(folder, ignore_errors=True)
            for name, data in files.items():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_bytes(data)
                (folder / name).chmod(mode)
        for case, files, mode in (("empty", {}, 0o755), ("one file missing", {"codex": b"codex"}, 0o755),
                                  ("one file different", dict(good, codex=b"mine"), 0o755), ("not executable", good, 0o644)):
            with self.subTest(case=case):
                lay(files, mode)
                folder.mkdir(parents=True, exist_ok=True)
                before = self.held()
                for _ in range(2):
                    self.run_it("deliver")
                    self.assertEqual(self.last(), ("codex", "0.180.0", "collision"))
                self.assertEqual(self.held(), before)
        shutil.rmtree(folder)
        folder.symlink_to(self.root / "elsewhere")
        self.run_it("deliver")
        self.assertEqual((self.last()[2], folder.is_symlink()), ("collision", True))
        folder.unlink()
        lay(dict(good, **{"mine.txt": b"notes"}))
        self.run_it("deliver")
        self.assertEqual(self.last()[2], "present", "the same files, whoever put them there")
        self.assertIn("codex-0.180.0/mine.txt", self.held())

    def test_a_copy_cut_between_two_files_is_not_kept_and_the_next_one_succeeds(self):
        self.codex("0.180.0")
        self.discover()
        ssh = (self.stubs / "ssh").read_text()
        for size in (0, 5, 7):  # the guest sees the stream end: at once, after the first file, or within the second
            self.stub("ssh", ssh.replace('exec sh -c "$last"', f'sh -c "head -c {size} | ( $last )"'))
            self.run_it("deliver")
            self.assertEqual((self.last()[2], self.held()), ("failed", {}))
            self.assertEqual([path.name for path in self.incoming.iterdir()], [".ducklab-tool-stage.lock"], "not even a folder")
        self.stub("ssh", ssh)
        self.run_it("deliver")
        self.assertEqual((self.last()[2], len(self.held())), ("handed-over", 3))

    def test_a_copy_stopped_just_before_its_final_name_is_cleared_and_repeated(self):
        self.codex("0.180.0")
        self.discover()
        program = self.libexec / "ducklab-tools"
        text = program.read_text()
        self.assertEqual(text.count("os.rename("), 1)
        program.write_text(text.replace("os.rename(", "os._exit(9) or os.rename("))
        for _ in range(2):
            self.run_it("deliver")
            self.assertEqual((self.last()[2], len(self.held())), ("failed", 3), "one incomplete copy, however often")
        self.assertFalse((self.incoming / "codex-0.180.0").exists())
        scratch = next(path for path in self.incoming.iterdir() if path.is_dir())
        program.write_text(text)
        (scratch / "mine.txt").write_text("notes")
        self.run_it("deliver")
        self.assertEqual(self.last()[2], "collision")
        self.assertEqual(list(self.held().values()), [b"notes"], "only the verified files are cleared")
        (scratch / "mine.txt").unlink()
        shutil.rmtree(scratch)
        outside = self.sentinel()
        scratch.symlink_to(outside)
        self.run_it("deliver")
        self.assertEqual(self.last()[2], "collision")
        self.untouched(outside)
        scratch.unlink()
        self.run_it("deliver")
        self.assertEqual((self.last()[2], len(self.held())), ("handed-over", 3))

    CODEX = {"codex": b"codex", "codex-code-mode-host": b"host", "codex-resources/bwrap": b"bwrap"}

    def sentinel(self):
        """A folder of somebody else's whose files are the very same as a staged version's."""
        outside = self.root / "outside"
        shutil.rmtree(outside, ignore_errors=True)
        for start in ("", "ducklab-tools/codex-0.180.0/", "codex-0.180.0/", "codex-resources/"):
            for name, data in self.CODEX.items():
                path = outside / start / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o755)
        (outside / "bwrap").write_bytes(b"bwrap")
        (outside / "bwrap").chmod(0o755)
        self.before = self.tree(outside)
        return outside

    @staticmethod
    def tree(folder):
        return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}

    def untouched(self, outside):
        self.assertEqual(self.tree(outside), self.before)

    def lay_link(self, link, outside):
        """The staged version as it should be, except that LINK leads elsewhere."""
        shutil.rmtree(self.home / "incoming", ignore_errors=True)
        (self.home / "incoming").unlink(missing_ok=True)
        folder = self.incoming / "codex-0.180.0"
        for name, data in self.CODEX.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
            (folder / name).chmod(0o755)
        path = self.home / link
        shutil.rmtree(path) if path.is_dir() else path.unlink()
        path.symlink_to(outside / "codex" if path.name == "codex" else outside)

    LINKS = ("incoming", "incoming/ducklab-tools", "incoming/ducklab-tools/codex-0.180.0",
             "incoming/ducklab-tools/codex-0.180.0/codex-resources", "incoming/ducklab-tools/codex-0.180.0/codex")

    def test_retiring_never_leaves_the_staging_folder_through_a_link(self):
        copy = dict(version="0.180.0", files={name: sha(data) for name, data in self.CODEX.items()})
        for link in self.LINKS:
            with self.subTest(link=link):
                outside = self.sentinel()
                self.lay_link(link, outside)
                gone = self.stage.retire(self.stage.host.settings()["guest_route"], "codex", copy)
                self.untouched(outside)
                self.assertTrue((self.home / link).is_symlink())
                self.assertEqual(gone, link.count("/") > 1, "with the folder itself out of reach it is tried again")
                if link.endswith("codex-resources"):
                    self.assertEqual(self.held(), {}, "the stager's own files beside the link are removed")

    def test_the_same_files_behind_a_link_are_not_a_delivered_copy_and_nothing_is_written_there(self):
        self.codex("0.180.0")
        self.discover()
        for link in self.LINKS:
            with self.subTest(link=link):
                outside = self.sentinel()
                self.lay_link(link, outside)
                self.run_it("deliver")
                self.assertEqual(self.last()[2], "collision" if link.count("/") > 1 else "failed")
                self.untouched(outside)
                self.assertTrue((self.home / link).is_symlink())
                self.assertEqual(self.status()["candidates"], [])
        shutil.rmtree(self.home / "incoming")
        self.incoming.mkdir(parents=True)
        (self.incoming / ".ducklab-tool-stage.lock").symlink_to(self.root / "made-elsewhere")
        self.run_it("deliver")
        self.assertEqual((self.last()[2], (self.root / "made-elsewhere").exists()), ("failed", False))

    def test_retiring_leaves_changed_files_and_an_empty_folder_that_somebody_made(self):
        copy = dict(version="0.180.0", files={name: sha(data) for name, data in self.CODEX.items()})
        route = self.stage.host.settings()["guest_route"]
        folder = self.incoming / "codex-0.180.0"
        folder.mkdir(parents=True)
        self.assertTrue(self.stage.retire(route, "codex", copy))
        self.assertTrue(folder.is_dir())
        (folder / "codex").write_bytes(b"codex")
        (folder / "codex-code-mode-host").write_bytes(b"mine")
        os.mkfifo(folder / "codex-resources")
        self.assertTrue(self.stage.retire(route, "codex", copy))
        self.assertEqual({path.name for path in folder.iterdir()}, {"codex-code-mode-host", "codex-resources"})

    def test_a_guest_with_little_space_gets_nothing(self):
        self.codex("0.180.0")
        self.discover()
        with mock.patch.object(self.stage, "GUEST_FREE_BYTES", 2 ** 60):
            self.run_it("deliver")
        self.assertEqual((self.last()[2], self.held()), ("no-space", {}))

    def test_a_candidate_is_in_the_guest_before_the_owner_is_asked_about_it(self):
        self.codex("0.180.0")
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"herdr"})
        self.discover()
        self.assertEqual(self.status()["candidates"], [], "there is nothing to try yet")
        self.run_it("deliver")
        self.assertEqual(set(self.held()), {"codex-0.180.0/codex", "codex-0.180.0/codex-code-mode-host",
                                            "codex-0.180.0/codex-resources/bwrap", "herdr-0.9.6/herdr"})
        self.assertEqual(len(self.status()["candidates"]), 2)
        shown = self.run_it("show")
        entry = json.loads(next(line for line in shown.splitlines() if '"codex"' in line).split("tools.json: ")[1])
        self.assertEqual((entry["approval"], entry["acceptance"], entry["version"]), ("", "", "0.180.0"), "the owner fills these in")
        receipts = (self.state / "receipts.jsonl").read_text()
        self.run_it("deliver")
        self.assertEqual((self.state / "receipts.jsonl").read_text(), receipts, "once is enough")

    def test_a_candidate_that_cannot_be_handed_over_for_days_is_reported(self):
        self.codex("0.180.0")
        self.discover()
        (self.incoming / "codex-0.180.0").mkdir(parents=True)
        for day, failing in ((27, 0), (29, 0), (30, 1)):
            self.at(2026, 12, day, 4, 10)
            self.discover()
            self.run_it("deliver")
            self.assertEqual((self.status()["failing"], self.status()["candidates"]), (failing, []))
        (self.incoming / "codex-0.180.0").rmdir()
        self.run_it("deliver")
        self.assertEqual((self.status()["failing"], len(self.status()["candidates"])), (0, 1))

    def test_the_guest_keeps_two_versions_of_a_tool_and_only_the_stagers_own_files_are_removed(self):
        for day, version in ((27, "0.180.0"), (34, "0.181.0"), (41, "0.182.0")):
            self.at(*(2026, 12, day) if day < 32 else (2027, 1, day - 31), 0, 30)
            self.codex(version)
            self.discover()
            self.run_it("deliver")
            if version == "0.180.0":
                (self.incoming / "codex-0.180.0/codex").write_text("the owner's own build")
        self.assertEqual({name.split("/")[0] for name in self.held()}, {"codex-0.180.0", "codex-0.181.0", "codex-0.182.0"})
        self.assertEqual([name for name in self.held() if "0.180.0" in name], ["codex-0.180.0/codex"])

    def test_a_replaced_release_replaces_only_the_stagers_own_copy(self):
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"herdr"})
        self.discover()
        self.run_it("deliver")
        self.github("herdrdev/herdr", "v0.9.6", {"herdr-linux-x86_64": b"again"})
        self.at(2027, 1, 3, 0, 30)
        self.discover()
        self.run_it("deliver")
        self.assertEqual((self.last()[2], self.held()), ("handed-over", {"herdr-0.9.6/herdr": b"again"}))

    def test_skills_are_reviewed_here_and_only_copied_on_request(self):
        entry = dict(version="1.3.3", integrity={"commit": "b" * 40}, files={"source.tar": sha(b"x")}, id="d" * 64, at=0)
        self.discover()
        catalog = self.catalog()
        catalog["tools"]["skills"] = entry
        (self.state / "catalog.json").write_text(json.dumps(catalog))
        (self.cache / "skills-1.3.3").mkdir()
        (self.cache / "skills-1.3.3/source.tar").write_bytes(b"x")
        self.run_it("deliver")
        self.assertFalse(self.incoming.exists())
        self.assertEqual(self.status()["candidates"], ["d" * 64])
        self.run_it("push", "skills")
        self.assertEqual(self.held(), {"skills-1.3.3/source.tar": b"x"})

    def test_a_push_by_hand_says_plainly_why_it_failed(self):
        self.codex("0.180.0")
        self.discover()
        (self.incoming / "codex-0.180.0").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "collision"):
            self.run_it("push", "codex")
        with self.assertRaises(ValueError):
            self.run_it("push", "herdr")

    def test_every_connection_takes_the_owners_configured_route(self):
        self.glow("3.2.0")
        config = self.root / "ssh_config"
        config.write_text("Host guest\n")
        config.chmod(0o600)
        settings = json.loads((self.root / "maintenance.json").read_text())
        (self.root / "maintenance.json").write_text(json.dumps(dict(settings, ssh_config=str(config))))
        self.discover()
        self.run_it("offer")
        calls = [line for line in (self.root / "ssh.log").read_text().splitlines() if line.startswith("-T")]
        self.assertGreaterEqual(len(calls), 2)
        for call in calls:
            self.assertIn(f" -F {config} -- guest ", call)
            self.assertIn("BatchMode=yes", call)


if __name__ == "__main__":
    unittest.main()
