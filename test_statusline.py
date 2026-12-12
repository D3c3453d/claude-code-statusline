"""Tests for statusline.py (stdlib only).

Run:            python3 -m unittest -v
Full fuzz (1M): STATUSLINE_FUZZ=1000000 python3 -m unittest -v

When context_window.used_percentage is null, 0 or missing, the output must stay
byte-identical to BASELINE (git show BASELINE:statusline.py), once BASELINE's
color codes are swapped for the current ones and the model name is colored.
"""
import importlib.util
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "statusline.py")
BASELINE = "78ad4c5"
# Fixed TZ (reset times) and HOME (the ~ in the directory segment).
ENV = dict(os.environ, TZ="UTC", HOME="/home/tester", PYTHONDONTWRITEBYTECODE="1")
FUZZ_PAIRS = int(os.environ.get("STATUSLINE_FUZZ", "100000"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NEW = load("statusline", SCRIPT)
G, Y, R, X = NEW.GREEN, NEW.YELLOW, NEW.RED, NEW.RESET


def run(script, stdin):
    p = subprocess.run([sys.executable, "-I", script], input=stdin,
                       capture_output=True, env=ENV, timeout=10)
    return p.stdout, p.stderr, p.returncode


def usage(i, cc=0, cr=0):
    return {"input_tokens": i, "cache_creation_input_tokens": cc,
            "cache_read_input_tokens": cr, "output_tokens": 5}


BASE = {"model": {"display_name": "Opus"},
        "workspace": {"project_dir": "/home/tester/p"},
        "rate_limits": {"five_hour": {"used_percentage": 12.3, "resets_at": 1765500000}}}


def payload(cw):
    return json.dumps({**BASE, "context_window": cw}).encode()


def ctx(tokens, size=None, **pct):
    """context_window dict; pass used_percentage=... to include the key."""
    cw = {"current_usage": usage(tokens)}
    if size is not None:
        cw["context_window_size"] = size
    cw.update(pct)
    return cw


# Payloads whose output must be byte-identical to BASELINE.
SAME_AS_BASELINE = {
    "pct missing, .5 rounding (109k/200k = 55%)": payload(ctx(109_000, 200_000)),
    "pct missing, split usage": payload({"current_usage": usage(1000, 2000, 106_000),
                                         "context_window_size": 200_000}),
    "pct null": payload(ctx(109_000, 200_000, used_percentage=None)),
    "pct 0": payload(ctx(109_000, 200_000, used_percentage=0)),
    "pct 0.0": payload(ctx(109_000, 200_000, used_percentage=0.0)),
    "yellow by %": payload(ctx(100_000, 200_000, used_percentage=None)),
    "red by %": payload(ctx(160_000, 200_000, used_percentage=None)),
    "yellow by 200k tokens": payload(ctx(200_000, 1_000_000)),
    "red by 350k tokens": payload(ctx(350_000, 1_000_000)),
    "no size": payload(ctx(500)),
    "small window": payload(ctx(7, 8192)),
    "current_usage null, pct set": payload({"current_usage": None, "context_window_size": 200_000,
                                            "used_percentage": 40}),
    # Shapes captured from Claude Code 2.1.346:
    "real: early session": payload({"total_input_tokens": 0, "context_window_size": 1_000_000,
                                    "current_usage": None, "used_percentage": None,
                                    "remaining_percentage": None}),
    "real: after /compact": payload({"total_input_tokens": 0, "context_window_size": 1_000_000,
                                     "current_usage": usage(0), "used_percentage": 0,
                                     "remaining_percentage": 100}),
    "no context_window": json.dumps(BASE).encode(),
    "garbage: empty": b"",
    "garbage: not json": b"not json",
    "garbage: list": b"[]",
    "garbage: null": b"null",
}


class BaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            src = subprocess.run(["git", "-C", HERE, "show", f"{BASELINE}:statusline.py"],
                                 capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as e:
            raise unittest.SkipTest(f"baseline {BASELINE} not available: {e}")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_script = os.path.join(cls.tmp.name, "statusline_baseline.py")
        with open(cls.old_script, "wb") as f:
            f.write(src)
        cls.OLD = load("statusline_baseline", cls.old_script)
        # BASELINE used basic ANSI colors and a dim separator; the current script
        # uses Claude Code's colors and an uncolored separator.
        cls.COLORS = [(cls.OLD.SEP, NEW.SEP)] + [(getattr(cls.OLD, n), getattr(NEW, n))
                                                 for n in ("GREEN", "YELLOW", "RED")]

    @classmethod
    def restyle(cls, s):
        """BASELINE output with the current colors."""
        for old, new in cls.COLORS:
            s = s.replace(old, new)
        return s

    def restyle_run(self, stdin):
        out, err, code = run(self.old_script, stdin)
        out = self.restyle(out.decode())
        # BASELINE printed the model name uncolored; BASE's is the only one used.
        out = out.replace(self.OLD.segment_model(BASE), NEW.segment_model(BASE), 1)
        return out.encode(), err, code

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_byte_identical_to_baseline(self):
        for name, stdin in SAME_AS_BASELINE.items():
            with self.subTest(name):
                new = run(SCRIPT, stdin)
                self.assertEqual(new, self.restyle_run(stdin))
                self.assertEqual(new[1:], (b"", 0))

    def test_fuzz_fallback_path(self):
        """(tokens, size) pairs with no usable pct: segment_context matches BASELINE."""
        rnd = random.Random(20261212)
        common = [8000, 8192, 16384, 32000, 32768, 64000, 100_000, 128_000, 131_072,
                  200_000, 256_000, 400_000, 500_000, 1_000_000]
        variants = [{}, {"used_percentage": None}, {"used_percentage": 0},
                    {"used_percentage": 0.0}]
        pairs = []
        for t in [*range(999_400, 999_600), *range(199_990, 200_010), *range(349_990, 350_010)]:
            pairs += [(t, s) for s in (1_000_000, 999_999, 500_000, 200_000)]
        while len(pairs) < FUZZ_PAIRS:
            s = rnd.choice(common) if rnd.random() < 0.4 else rnd.randint(8000, 1_000_000)
            if rnd.random() < 0.5:
                pairs.append((rnd.randint(1, int(s * 1.2)), s))
                continue
            # 50% / 80% color edges and .5% rounding edges, +-1 token
            edges = (math.floor(s * 0.5), math.floor(s * 0.8),
                     int(s * (rnd.randint(0, 119) + 0.5) / 100))
            pairs += [(max(e + d, 1), s) for e in edges for d in (-1, 0, 1)]
        diffs = []
        for i, (t, s) in enumerate(pairs):
            data = {"context_window": ctx(t, s, **variants[i % 4])}
            old, new = self.restyle(self.OLD.segment_context(data)), NEW.segment_context(data)
            if old != new:
                diffs.append((t, s, variants[i % 4], old, new))
        self.assertEqual(diffs[:10], [], f"{len(diffs)} of {len(pairs)} pairs differ")


class ContextFormatTests(unittest.TestCase):
    def check(self, cw, expected):
        self.assertEqual(NEW.segment_context({"context_window": cw}), expected)

    def test_estimate_format(self):
        self.check(ctx(40_000, 200_000, used_percentage=25), f"{G}ctx 40k/~160k (25%){X}")
        self.check(ctx(40_000, 200_000, used_percentage=24.6), f"{G}ctx 40k/~163k (25%){X}")
        self.check(ctx(40_000, used_percentage=25), f"{G}ctx 40k/~160k (25%){X}")
        # Captured from Claude Code 2.1.346 (auto-compact window 400k on a 1M model):
        self.check(ctx(67_354, 1_000_000, used_percentage=17), f"{G}ctx 67k/~396k (17%){X}")

    def test_color_thresholds(self):
        self.check(ctx(80_000, 200_000, used_percentage=49), f"{G}ctx 80k/~163k (49%){X}")
        self.check(ctx(80_000, 200_000, used_percentage=50), f"{Y}ctx 80k/~160k (50%){X}")
        self.check(ctx(130_000, 200_000, used_percentage=79), f"{Y}ctx 130k/~165k (79%){X}")
        self.check(ctx(130_000, 200_000, used_percentage=80), f"{R}ctx 130k/~162k (80%){X}")
        self.check(ctx(200_000, 1_000_000, used_percentage=21), f"{Y}ctx 200k/~952k (21%){X}")
        self.check(ctx(350_000, 1_000_000, used_percentage=37), f"{R}ctx 350k/~946k (37%){X}")

    def test_fallback_format(self):
        self.check(ctx(109_000, 200_000), f"{Y}ctx 109k/200k (55%){X}")
        self.check(ctx(500), f"{G}ctx 500{X}")
        self.check({"current_usage": None, "used_percentage": None}, None)

    def test_low_pct_hides_estimate(self):
        """used_percentage is an int, so below 10% the implied window is too rough to show."""
        self.check(ctx(30_000, 1_000_000, used_percentage=7), f"{G}ctx 30k (7%){X}")
        self.check(ctx(4_000, 1_000_000, used_percentage=1), f"{G}ctx 4k (1%){X}")
        self.check(ctx(36_000, used_percentage=9), f"{G}ctx 36k (9%){X}")
        self.check(ctx(40_000, 1_000_000, used_percentage=10), f"{G}ctx 40k/~400k (10%){X}")
        # Captured: one payload had pct of context_window_size (1M) instead of the 400k window.
        self.check(ctx(68_895, 1_000_000, used_percentage=7), f"{G}ctx 69k (7%){X}")
        # Token thresholds still color it.
        self.check(ctx(200_000, 4_000_000, used_percentage=5), f"{Y}ctx 200k (5%){X}")
        self.check(ctx(350_000, 4_000_000, used_percentage=9), f"{R}ctx 350k (9%){X}")

    def test_bad_pct_falls_back_to_size(self):
        """A used_percentage that is not a real number >= 1 is ignored."""
        bad = ["45", "0", True, 5e-324, 0.5, -5, float("nan"), float("inf"), float("-inf"), [], {}]
        for pct in bad:
            with self.subTest(pct=pct):
                self.check(ctx(40_000, 200_000, used_percentage=pct), f"{G}ctx 40k/200k (20%){X}")
                self.check(ctx(40_000, used_percentage=pct), f"{G}ctx 40k{X}")


class StyleTests(unittest.TestCase):
    def test_claude_code_colors(self):
        C = NEW.CLAUDE
        self.assertEqual(NEW.segment_model({"model": {"display_name": "Opus"}}), f"{C}Opus{X}")
        self.assertEqual(NEW.segment_model({"model": {"id": "claude-opus-5-5"},
                                            "effort": {"level": "high"}}),
                         f"{C}claude-opus-5-5{X} high")
        self.assertEqual(NEW.segment_lines({"cost": {"total_lines_added": 3}}), "+3 −0")
        self.assertEqual(NEW.SEP, " │ ")
        limits = {"five_hour": {"used_percentage": 50}, "seven_day": {"used_percentage": 80}}
        self.assertEqual(NEW.segment_rate_limits({"rate_limits": limits}),
                         f"{Y}5h 50%{X} · {R}7d 80%{X}")
        limits = {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}
        self.assertEqual(NEW.segment_rate_limits({"rate_limits": limits}),
                         "5h 10% · 7d 20%")


class NeverCrashTests(unittest.TestCase):
    """Odd but valid JSON: exit 0, no stderr, exactly one line of output."""

    ODD = [
        ctx(40_000, 200_000, used_percentage="45"),
        ctx(40_000, 200_000, used_percentage=True),
        ctx(40_000, 200_000, used_percentage=5e-324),
        ctx(40_000, 200_000, used_percentage=-5),
        ctx(40_000, 200_000, used_percentage=[]),
        ctx(40_000, 200_000, used_percentage=float("nan")),
        ctx(40_000, 200_000, used_percentage=float("inf")),
        ctx(40_000, "200000"),
        {"current_usage": "x"},
        {"current_usage": {"input_tokens": "5"}},
        [],
        "context",
    ]

    def test_odd_inputs(self):
        cases = [payload(cw) for cw in self.ODD]
        cases += [json.dumps({"model": "Opus"}).encode(), b"{", "ü".encode(), b"\xff\xfe"]
        for stdin in cases:
            with self.subTest(stdin=stdin[:80]):
                out, err, code = run(SCRIPT, stdin)
                self.assertEqual((err, code), (b"", 0))
                self.assertTrue(out.endswith(b"\n") and out.count(b"\n") == 1, out)


if __name__ == "__main__":
    unittest.main()
