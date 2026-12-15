# Verification of the NBC 105:2025 cl. 5.5 checks (drift, displacement, building separation) and the cl. 5.4.2 torsion check

Scope: `generate_sls_drift_report.py` + `nbc105_drift.py` + `config/nbc105_drift.yaml`.
Code text used: NBC 105:2025 (Second Revision) as reproduced in the nbc105-expert reference. Items marked **needs engineer review**
must be confirmed against the printed code.

## Clause by clause

| Clause | Requirement | Implementation | Data source |
|---|---|---|---|
| 5.5.1.1 | ULS design deflection = ESM deflection x Rmu | ETABS ULS drift / displacement x Rmu | ETABS `31_Joint_Drifts`, `32_Joint_Displacements`; Rmu from `config/seismic_formulas.yaml` or `--uls-scale` (no longer a hard-coded argparse default) |
| 5.5.1.2 | SLS deflection unmultiplied | no factor on SLS results | ETABS SLS tables (`sls_tables/`) |
| 5.5.3 | inter-story deflection / story height <= 0.025 (ULS), 0.006 (SLS), effective stiffness of cl. 3.4 | worst corner/edge joint per story, all steps enveloped; panels `ULS_Drift_Check.jpg`, `SLS_Drift_Check.jpg` | joint drifts; limits from `config/nbc105_drift.yaml` |
| 5.5.2 | separation s >= SRSS(D1, D2) | `Building_Separation_Check.jpg`; D from the max joint displacement per floor over all steps x Rmu, linear interpolation between floors, evaluated up to the lower roof | this building: ETABS tables; adjacent block: `inputs/building_separation.yaml` only |
| 5.4.2.1 | torsional irregularity if max/min displacement > 1.5, force at the centre of mass | `Torsional_Irregularity_Check.jpg`; zero-eccentricity step only | joint displacements, step order from the `.e2k` |
| 5.4.2.2 | extreme torsion > 2.5 not permitted | same panel, category `extreme` -> FAIL | same |
| 6.5 / Table 6-1 | optional kd | informative only; value now looked up from the number of stories (was fixed at 0.94 = 3 stories) | `config/nbc105_drift.yaml` |

## Corrections made to the earlier implementation

1. **Torsion basis.** The old code took the worst ratio over all result steps, i.e. including the +/-5 % accidental-eccentricity
   steps. Cl. 5.4.2.1 refers to the lateral force applied at the centre of mass. The check now uses the zero-eccentricity step,
   read from the `.e2k` (`SEISMIC ... DIR "X X+ECC X-ECC"`) and confirmed from the results themselves (u1 = (u2+u3)/2 at every joint,
   max error 0.0005 mm for both cases). The +/-5 % envelope stays on the panel as information.
2. **Minimum displacement.** The old value was `2*Avg - Max` from the ETABS Story Max/Avg table. That equals the true minimum only if
   ETABS' average is exactly the mean of the two extreme points. It is now the **measured minimum over the joints of the story**
   (and the maximum likewise), with the joint labels printed. The ETABS-derived ratio is kept as a cross-check column; the script warns
   when the two differ by more than 0.05. Checked on this model: the minimum and maximum joints lie at opposite plan ends, one rigid
   diaphragm per story.
3. **Roof displacement limits (0.025 H, 0.006 H).** Not in NBC 105:2025 (cl. 5.5.3 limits the drift ratio only). Now shown as
   "Reference", never decides compliance.
4. **Rmu** default 4.0 was written in code; it is read from configuration now. **Limits / clause numbers** moved to `config/nbc105_drift.yaml`.
5. Stale docstring "extreme torsion > 1.8" corrected (2.5, cl. 5.4.2.2).
6. New: ULS drift panel, building-separation panel.

## Results on the committed Sunil Kumar Rai model (ETABS 19 tables)

| Check | Result |
|---|---|
| SLS drift | max 0.00231 (EQY, Story2) < 0.006 |
| ULS drift x Rmu (4) | max 0.01415 (EQY, Story2) < 0.025 |
| Torsion, centre-of-mass step | EQX 17.340 / 16.436 = 1.055 (Story2); EQY 20.749 / 18.649 = 1.113 (Story2); both < 1.5 |
| Torsion, with +/-5 % ecc. (information) | EQX 1.273, EQY 1.187 |
| Building separation | not applicable: no adjacent block declared |

## Open points for the engineer

* **Building separation equation (cl. 5.5.2)** is illegible in the source text. The SRSS form is implemented (design deflections per
  5.5.1, and the clause structure / code preface point to SRSS). **needs engineer review.**
* **Applied force.** The ETABS ULS user coefficient 0.166 with Ch = 2.5, Rmu = 4, Omega_u = 1.5 implies Z*I = 0.398, while
  `config/seismic_formulas.yaml` holds Z = 0.35, I = 1.0. The drifts scale directly with the applied force, so confirm Z (and the
  coefficient) for this site. The script prints this as a WARN.
* `config/seismic_formulas.yaml` names the factor `Omega_s: 1.5` inside `Cd = C(T)*Z*I/(Rmu*Omega_s)`; for ULS NBC 105:2025 uses Omega_u
  (1.5 for RC frames, Table 5-2) and Omega_s = 1.25 only for SLS. Not changed here.
* To evaluate separation, supply the neighbour in `inputs/building_separation.yaml` (see the `.example.yaml`).
