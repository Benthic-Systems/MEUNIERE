# MEUNIERE hybrid driver build report (2026-12-16)

Static, offline implementation only. No VM, no QEMU, no emulator, no adb
execution, no device connection, no game client and no taps were used at
any point during this build. Recorded screenshots were read read-only;
no existing evidence directory was modified.

Gauge restated only, unchanged by this work: confidence 10% (6-25), score
45/100, canonical anim p90 [P1] 60.2 ms, target <=33.3 ms.

Repository: `E:\MEUNIERE\` (local git repository, no remote).
Name: MEUNIERE, chosen by the user; it is not an acronym.

## 1. Scope

A small host-side FGO battle driver combining FGA-style authored policy
(a text config that says what to tap) with FGO-py-style host detection
(OpenCV template matching over adb screenshots). Deliberately excluded:
adaptive battle AI, crit/chain scoring, skills, Mystic Code, support
selection, Command Spells, OCR, servant-face recognition, enemy HP
reading and brave-chain logic.

## 2. Design recap

### 2.1 Transport layer (interface only, never executed here)

`zerosail_driver/transport.py` defines a `Transport` interface with two
implementations.

- `AdbTransport` wraps the pinned adb binary
  `E:\digitalis\part2\sdk\platform-tools\adb.exe` with serial pinned to
  `127.0.0.1:5556`. It performs an explicit `connect`, uses
  `exec-out screencap -p` for frames, `shell input tap x y` for taps and
  `exec-out cat` plus a SHA-256 check for byte-exact pulls. It refuses to
  construct unless `consent.live_taps` is true and `consent.live_serial`
  equals the pinned serial. It is the only class in the package that may
  spawn a process, and the CLI in this version never constructs it.
- `DryRunTransport` reads recorded frames from disk in order and records
  taps in memory. It spawns nothing.

No airtest, no minitouch, no GUI automation.

### 2.2 Detection layer (offline-testable, native 1024x768)

`zerosail_driver/detection.py` matches templates with
`cv2.matchTemplate` and `TM_SQDIFF_NORMED`, optionally with an alpha
mask, exactly the FGO-py matching method. Default thresholds are
FGO-py's published ones: compare 0.05, select 0.20, both configurable.

Our templates are native 1024x768 crops of our own screenshots, so no
crop+upscale step is applied - a deliberate difference from FGO-py's
1280x720 upscale path. The prior offline test showed upscaling is
unnecessary when native templates exist; if native matching had
underperformed, the driver would have switched to the validated 96-px
border crop + 1.25x upscale and been re-tested. It did not need to.

Detected, and only these: card-selection screen present (all five face
card colour labels recognised), the five face-card colours
Buster/Arts/Quick in their fixed slots, weak/resist overlays, NP charge
gauges and the Attack button.

Search geometry is expressed in the 1280x720 game space and mapped to the
1024x768 screen through the letterbox transform in
`zerosail_driver/coords.py` (see 2.6). Reference rects: card colour
`(80+257*i, 537, 131+257*i, 581)`, overlay `(180+257*i, 318,
226+257*i, 417)`, NP gauge `(144+319*i, 679, 156+319*i, 684)`, all from
FGO-py's published geometry used as a method reference only.

States: `CARD_SELECTION` (all five colours recognised), `ATTACK_READY`
(Attack button recognised, no card colours), `UNKNOWN` (anything else).
An evidence finding drove this split: on the 26 attack-visible frames the
Attack button scores under 0.001 but no card colour is present, while on
the 13 card-selection frames all five colours match but the Attack button
does not (scores 0.245-0.321). The two elements are mutually exclusive
in our evidence, so the state machine treats them separately.
`ATTACK_READY` and `UNKNOWN` both park.

### 2.3 Policy layer

`zerosail_driver/policy.py`. Two modes.

- `fixed-slot`: tap three fixed card coordinates in a configured order,
  then Attack. Replicates the Stage 3 / matched-1024x768 macro, no card
  selection by type.
- `np-aware`: when the configured wave is reached and the configured
  servant's NP charge gauge reads as charged, tap the configured NP card
  coordinate first and only two face cards after it (three cards plus
  Attack is the game maximum).

Both modes: no skills, no Mystic Code taps, no support selection, no
Command Spell by default. Any unrecognised screen or missing template is
parked with a reason, never guessed.

Config fields (schema in `config/schema.json`, validator in
`zerosail_driver/config.py`): `mode`, `cards.slot_coords` (default
(130,520) (320,520) (510,520)), `cards.order`, `cards.attack_coord`
(default (915,590)), `wave.source` (`static`, `filename`,
`increment_after_attack`), `np.servant_slot`, `np.wave`, `np.card_coord`,
`np.charge_threshold`, `consent.live_taps`, `consent.live_serial`,
`park_on_unknown` (must be true), `tap_delay_ms`, `templates_dir` and
`thresholds.compare` / `thresholds.select`.

### 2.4 Audit logging

`zerosail_driver/audit.py`. One JSONL record per processed frame: host UTC
timestamp, frame path and SHA-256, detected state, per-template match
scores (attack, each card's colour scores, weak/resist, NP gauge means),
wave, turn, chosen action, tap coordinates and `dry_run` / `live`
markers. Per-action logging is never suppressed (release FGA suppresses
it; this driver does not). The driver only reads screenshots and its own
templates: no credential or account data is read, logged or hashed.

### 2.5 Driver lifecycle

`zerosail_driver/cli.py`: subcommands `dryrun`, `selftest`,
`config-validate`. No GUI, no web server, no live-device command.
`dryrun` consumes recorded frames (single image, directory, TSV with an
`abs_path` column, or path list), writes the full action log plus
annotated decision screenshots, and never spawns adb.

### 2.6 Coordinate spaces

`zerosail_driver/coords.py`. Guest/display space (1024x768, what
`input tap` consumes) and screenshot space are identical on this guest.
The 16:9 game picture is expressed in a 1280x720 reference letterboxed
inside the 4:3 display: rows 96..671, because
768 - 1024*9/16 = 192 and 192 >> 1 = 96. Conversions use exact rational
arithmetic.

## 3. Files

All committed files are ASCII. Sizes in bytes, SHA-256.

| file | bytes | sha256 |
|---|---|---|
| `README.md` | 7628 | `8018D59FBFFB344A6D2972B4638C2F826EFFC1C11C4820A4B1BDDA841EA5D6E5` |
| `config/schema.json` | 3654 | `DB70F1FE06E6B631029033C221D0BAF998D42387D4052365D37FE24E2D74CB20` |
| `config/example-fixed-slot.json` | 608 | `ED63152693AC0CE58B5E508828A65CB00994A3D70142DAEEE020D45DDABE676D` |
| `config/example-np-aware.json` | 627 | `1DDA9F424AF997E3F3DDB80C9B03FDE5442209DCD6A0BFBD2312873FE83EAD78` |
| `zerosail_driver/__init__.py` | 102 | `68640F00EB848A69EB5EB9C5DD66A5D35817B02F12EE14EAF767E355E9CE634A` |
| `zerosail_driver/constants.py` | 433 | `07ADA0286975CF169B1969CBC0473852955850BFB17A4475BA264F904D995BD8` |
| `zerosail_driver/coords.py` | 2478 | `4F40424433175F0221824138C186D62AFCD7590E5D4C54F541C04362978E90A4` |
| `zerosail_driver/config.py` | 7814 | `97F78449C5FACDD0E7D6EDCE5D41B9920F8A18F69F0115943BBCA9A2889CB080` |
| `zerosail_driver/transport.py` | 6187 | `F6EF8DB742999F20416149EB0A9B8FD5E875C412084053E4F26C438C3CFAF705` |
| `zerosail_driver/detection.py` | 7357 | `78E238E137D97863A81A4C8C19CC7D0C84C7A3DA32F8B702A8536975D679888C` |
| `zerosail_driver/policy.py` | 4093 | `85B4B30DC36A1ADBB64C9CB7FBAA4B432B9479ABB6889CFB4D4ADA06860B383E` |
| `zerosail_driver/audit.py` | 2796 | `5AF2F4674320D7AF7E5804676D12E29CB77F111CB3B460F083D69F57F4002666` |
| `zerosail_driver/driver.py` | 4542 | `DE144053199AB0C7AC6AD83FA63510F030DA6DA75313A246C41AB66ADFE12349` |
| `zerosail_driver/cli.py` | 5070 | `91818CA5BB571BC2E09C9CEEB89AB3B55A7AEAE58DF66D642FAB8B2143547091` |
| `tests/__init__.py` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `tests/fixtures.py` | 1885 | `2D211D082D1A660A6E60301B477741BD05FD589BA5876B45631F33CE9BDC5753` |
| `tests/labelled_cards.tsv` | 1163 | `DF9A07DBF3F6DBE35CC59255E10B703386D56E6D4A771FF2B392E63219A2D12F` |
| `tests/test_cli.py` | 1631 | `7646A77BDBC6EBC2D6F6A9B7FF82C4DF4191A9554CB3D0327FD1542BF7F428D8` |
| `tests/test_config.py` | 4493 | `8731504494DF51DB745F2D3D3BB0E9877732D50887BAB093CCD6DA5419B5BF76` |
| `tests/test_coords.py` | 2442 | `CC352EE5484F481ECBB9D62310AE9EB4E549D87C4382BA861619661DE5ACD0B7` |
| `tests/test_detection_offline.py` | 2212 | `324FA962BE18F970F0AB8AF88D8CC8FA03ECBECD5C3094E3A8ECBC65E76AFCF8` |
| `tests/test_dryrun_no_adb.py` | 2831 | `F03F8D4B6E6BD412B310F67656D0AEDECD389747163B8A0BDB64AADC27922DA1` |
| `tests/test_park_on_unknown.py` | 2500 | `4BE5FA7B000DA212478AC1B07E50DB86F861A00B6A6B5CA25507A223AB0DB540` |
| `tests/test_transport.py` | 3975 | `DEDC2B92AA34393EFF6BA235E9F05AED001C75E38E6370D1367EF111A049E7D3` |
| `tools/build_templates.py` | 4098 | `32A7413915B833E1E5CBA6A23366CEA277B7FA9D5ECAD2055CD7A5861E1BF885` |
| `tools/run_selftest.py` | 24264 | `AE2C086B132354AF7236C7A92C618D9C63DA109EC38D527B19B64410D05233F4` |
| `templates/attack.png` | 2171 | `A2D973E3E977AAC66706F8CF77D878689DB6BA7A5CFEF6809B7DBA024722ACED` |
| `templates/arts.png` | 896 | `E9F8CCDBA234BD4CACE34228FF75C7FA5891492BA91310C3CF896F42F42B405E` |
| `templates/quick.png` | 654 | `636B0DB588178DC20C9717B54724B7C70241561EE68CCB620A21866210140C2E` |
| `templates/buster.png` | 865 | `A49C50CC9CCA3A07EEB03AD2D61F86A556F4178E859421C94A3D7A787F2A83D1` |
| `templates/weak.png` | 762 | `EBEF4FF94CBD3F06F41E45F67BCF8ED4C3E75DF49E5F012809B4EE08489CEE0F` |
| `templates/resist.png` | 786 | `9CEE1AAFB87665F3FEA931A9F0B4F186659233DE1E06D09972DA547FE3073D76` |
| `templates/PROVENANCE.tsv` | 1849 | `4B5CD734AB757E406E62C777D72783CE2E9A5727E61764042C9A2CC728ED5143` |

## 4. Template provenance

Six own templates, every one a native 1024x768 crop of a ZEROSAIL
evidence screenshot. No FGO-py template file is copied or vendored.

| template | source screenshot | crop rect | size | sha256 |
|---|---|---|---|---|
| attack | `workload-survey-20261216T063105Z\battle\probe1-xe-battle1-wait2.png` | 925,606,965,640 | 40x34 | `A2D973E3...722ACED` |
| arts | `workload-survey-20261216T063105Z\battle\battle001-attack.png` | 73,538,101,554 | 28x16 | `E9F8CCDB...2B405E` |
| quick | `workload-survey-20261216T063105Z\battle\battle001-attack.png` | 480,538,508,554 | 28x16 | `636B0DB5...140C2E` |
| buster | `workload-survey-20261216T063105Z\battle\battle001-attack.png` | 685,538,713,554 | 28x16 | `A49C50CC...2A83D1` |
| weak | `stage3matched\counted\boot01-A\setup\15_cardphase_1x.png` | 149,392,173,407 | 24x15 | `EBEF4FF9...489CEE0F` |
| resist | `workload-survey-20261216T063105Z\battle\battle019-card2.png` | 353,386,377,401 | 24x15 | `9CEE1AAF...073D76` |

Full 64-character hashes, the source screenshot hashes and the crop
notes are in `templates/PROVENANCE.tsv` (SHA-256
`4B5CD734AB757E406E62C777D72783CE2E9A5727E61764042C9A2CC728ED5143`).

## 5. Acceptance checks

Harness: `tools/run_selftest.py`. Evidence:
`E:\MEUNIERE\evidence\zerosail-driver-selftest-20261216T085649Z\`
(37 files, 15,264,346 bytes; `manifest.csv` SHA-256
`84FD598F778900ACFED26F2066DA0BB3F3FFD1D9836D04140C1E9B82BB6B6F5E`,
36 manifest rows excluding itself).

Environment: Python 3.14.8, OpenCV 5.1.0 (opencv-python-headless
5.1.0.95), NumPy 2.5.5, Windows 11; dedicated venv
`C:\Users\alyss\AppData\Local\Temp\opencode\zerosail-driver-venv\`;
nothing installed into the base miniconda environment.

| check | result | numbers |
|---|---|---|
| AC1 config parser unit tests | PASS | 5/5 config tests pass (28/28 tests overall) |
| AC2 attack button | PASS | 26/26 under 0.05; max 0.000006, median 0.000006, min 0.0 |
| AC2 card colour argmin | PASS | 65/65 correct; best score max 0.024508, median 0.003059; min margin 0.201740, median 0.274868 |
| AC3 coordinate round trip | PASS | 12/12 mappings exact (4 points x 3 directions) |
| AC4 park on unknown | PASS | PARK at seq 1 with the frame SHA-256, 0 taps |
| AC5 dry run | PASS | 6 scenarios, 19 JSONL lines, 0 process spawns |

Per-template colour statistics over the 65 labelled positions
(gt_score = score of this template where it is the ground truth,
other_score = where it is not):

| template | n (is gt) | gt score min/median/max | other score min/median/max |
|---|---|---|---|
| Arts | 26 | 0.0 / 0.000967 / 0.005906 | 0.205357 / 0.351 / 0.382768 |
| Quick | 17 | 0.0 / 0.008432 / 0.024508 | 0.260186 / 0.2763985 / 0.383294 |
| Buster | 22 | 0.0 / 0.0058955 / 0.017652 | 0.302351 / 0.476385 / 0.500432 |

Extra descriptive rows (not acceptance gates):

- Weak overlay: 55/55 labelled positions under the 0.20 select
  threshold; score max 0.066072, median 0.022683, min 0.0. It does not
  reach the 0.05 compare threshold everywhere, and the template carries
  no alpha mask.
- Resist overlay: own template self-matches its source frame but does
  not generalise across frames (cross-frame scores up to about 0.8), so
  resist detection is implemented but not validated. The FGO-py resist
  template with its alpha mask does match these frames, but that asset
  cannot be vendored.
- NP charge gauge: 39 readings over the 13 card frames, min 46.592,
  median 47.442, max 54.935 against the 55.0 threshold. No NP-charged
  frame exists in the evidence, so NP detection has no positive real
  sample; the rule is exercised only synthetically.
- Input integrity: 39/39 frame hashes match `selection.tsv`.

Dry-run scenarios (all with `subprocess.run`, `subprocess.Popen`,
`subprocess.call`, `os.system` and `AdbTransport.__init__` patched to
raise; zero spawns observed):

| scenario | frames | lines | taps | outcome |
|---|---|---|---|---|
| cards-fixed | 13 | 13 | 52 | all card frames act |
| attack-ready | 2 | 1 | 0 | PARK on frame 1, run stops |
| unknown | 1 | 1 | 0 | PARK, frame hash recorded |
| mixed | 2 | 2 | 4 | act then PARK on frame 2 |
| np-guard | 1 | 1 | 0 | PARK: NP armed but gauge 46.78/47.38/54.50 < 55 |
| np-not-armed | 1 | 1 | 4 | wave 1 != NP wave 2, normal taps |

## 6. Known limits

- No live testing: the driver has never talked to a guest, emulator or
  device. `AdbTransport` is exercised only with a stubbed `_run` that
  records the argv it would execute.
- No alpha masks on our templates yet; a cross-frame variance mask was
  tried but was not discriminative, so it was dropped. Weak/resist
  matching would benefit from a properly derived own mask.
- Resist template does not generalise across frames (see above).
- NP detection is unvalidated and its inherited threshold (55) sits only
  0.065 above the brightest uncharged gauge observed (54.935). Do not
  enable `np-aware` live before calibrating.
- The card-colour ground truth is 3 frames from classification logs and
  10 from visual labels by the prior test operator; the visual labels
  are a weaker tier.
- Attack template provenance is one frame; it matches all 26
  attack-visible frames at under 1e-5, but a different UI scale or locale
  would need new templates.
- The driver is stateless across the turn boundary beyond a wave counter
  and turn counter; it does not confirm that its taps landed.

## 7. Licensing

Independent reimplementation of a published method. No FGO-py code and
no FGO-py template asset is vendored: templates are our own crops of our
own screenshots. FGO-py is AGPL-3.0 and was read as a method reference
only. No license file is included yet; the licensing choice for this
repository belongs to the owner.

## 8. Next-step conditions

1. D-2 combined-instrument validation comes first (direct tracefs plus
   240 ms SurfaceFlinger sampler with an explicit clock mapping).
2. Driver validation happens in a prep VM session by piggybacking on an
   already-required launch, never inside a measured capture window.
3. No capture is authorised by this build. The 70 s capture remains not
   authorised.
