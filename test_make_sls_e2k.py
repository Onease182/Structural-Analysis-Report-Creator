"""SLS base-shear coefficient must come from the exact ULS value, not the 3-decimal e2k number."""
import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import make_sls_e2k as m  # noqa: E402

E2K = '''$ LOAD PATTERNS
  LOADPATTERN "EQX-ULS"  TYPE "Quake"  SELFWEIGHT 0
  LOADPATTERN "EQY-ULS"  TYPE "Quake"  SELFWEIGHT 0
$ LOAD CASES
  LOADCASE "EQX-ULS"  TYPE "Linear Static"
  LOADCASE "EQY-ULS"  TYPE "Linear Static"
$ LOAD PATTERNS SEISMIC
  SEISMIC "EQX-ULS"  "User Coefficient"  SHEARCOEFF {cd}  HEIGHTEXPONENT 1
  SEISMIC "EQY-ULS"  "User Coefficient"  SHEARCOEFF {cd}  HEIGHTEXPONENT 1
'''


def ns(**kw):
    d = dict(uls_x="EQX-ULS", uls_y="EQY-ULS", sls_x="EQX-SLS", sls_y="EQY-SLS", beam_uls=0.35, col_uls=0.70,
             beam_sls=0.70, col_sls=0.90, rmu=4.0, omega_u=1.5, omega_s=1.25, cs_factor=0.20, decimals=4,
             strict=False, ct=None, cd_uls=None)
    d.update(kw)
    return argparse.Namespace(**d)


def coeffs(text):
    return [float(l.split("SHEARCOEFF")[1].split()[0]) for l in text.splitlines() if "SHEARCOEFF" in l]


class SlsCoefficient(unittest.TestCase):
    def test_rounded_e2k_value_warns(self):
        out, log, prob = m.convert(E2K.format(cd="0.166"), ns())
        self.assertEqual(coeffs(out), [0.1594, 0.1594])
        self.assertTrue(any("WARNING" in l and "rounded" in l for l in log))
        self.assertTrue(any("0.16000" in l for l in log))          # range / candidate shows the exact SLS value

    def test_exact_ct_gives_exact_sls(self):
        out, log, prob = m.convert(E2K.format(cd="0.166"), ns(ct=1.0))
        self.assertEqual(coeffs(out), [0.16, 0.16])
        self.assertEqual(prob, [])

    def test_exact_cd_uls(self):
        out, _, prob = m.convert(E2K.format(cd="0.166"), ns(cd_uls=1 / 6))
        self.assertEqual(coeffs(out), [0.16, 0.16])
        self.assertEqual(prob, [])

    def test_inconsistent_exact_value_is_a_problem(self):
        _, _, prob = m.convert(E2K.format(cd="0.166"), ns(ct=0.9))
        self.assertTrue(any("does not match" in p for p in prob))

    def test_four_decimal_value_no_warning(self):
        out, log, _ = m.convert(E2K.format(cd="0.1458"), ns())
        self.assertEqual(coeffs(out), [0.14, 0.14])
        self.assertFalse(any("WARNING" in l for l in log))


if __name__ == "__main__":
    unittest.main()
