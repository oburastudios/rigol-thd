# Changelog

Version numbers follow [Semantic Versioning](https://semver.org/).

## [2.5.0]

### Added
- **Frequency response: gain against frequency.** The built-in generator
  steps through a range (logarithmic points) at a fixed level; one
  channel reads the device's output, a second one -- recommended -- its
  input, both from one capture. A sine of the generator's frequency is
  fitted to each (amplitude and phase); their ratio is the gain, the
  difference the phase (`rigol_thd/freqresp.py`).
  - With an input channel the oscilloscope's AC coupling and bandwidth and
    the generator's level cancel; without one the input is the set level
    and no phase is given.
  - An output divider's ratio (`atten`) is multiplied back, for a power
    amplifier read through one.
  - Summary: the gain at the point nearest 1 kHz, the -3 dB corners
    (interpolated on the log axis, "below/above" when the response is
    still flat at an end), the deviation over the range. Clipped points
    are marked and left out.
  - A record whose frequency is off the generator's (taken before it
    moved) is read again; the generator is put back afterwards, also on
    failure.
  - Web: a *Frequency response* card (generator, output and input
    channels, level, range, points, attenuator, settle) with a gain chart
    (log frequency, phase on a second axis, -3 dB marked), the summary, a
    folding table, CSV/JSON downloads; progress dialog; `GET/POST
    /api/fresp`, `/api/download/fresp`, `fresp_json`, `fresp_png`.
  - CLI: `--fresp START:STOP:POINTS`, `--fresp-level`, `--fresp-in`,
    `--fresp-atten` (with `--ch`, `--gen-source`, `--sweep-settle`);
    `--out` writes `_fresp.csv`, `_fresp.json` and, with matplotlib,
    `_fresp.png` (`plotting.plot_fresp`).
  - Simulation: `amp=G` (with `amp_ch`, `amp_fl`, `amp_fh`) puts an
    amplifier of known response in front of a channel; every other
    channel sees the generator. V/div is per channel.
  - `tests/test_fresp.py`: gain within 0.002 dB and phase within 0.01
    degrees of the model from 5 Hz to 200 kHz; SCPI against the mock;
    web and command line.
- `auto_setup(extra=...)`: further channels switched on, coupled,
  band-limited and scaled on their own.

### Changed
- README, *How low you can go*: on the MSO5104 (firmware 00.01.03) WORD
  data carries 8 significant bits (25 codes a division), so HRES does not
  add resolution at the computer; the measured floor is about 0.2 % THD,
  not 0.01 %.

## [2.4.4]

### Changed
- **The level sweep skips the sine fit.** The verdicts come from the FFT
  harmonics alone; the fit only added a second opinion per point and took
  9 of the ~13 s a level takes on a Pi 3. Measurements outside the sweep
  keep it as set.

### Notes
- First clean sweeps on the real instrument (MSO5104, generator 1 to
  CH1, 0.1-1 Vrms, scale held at 0.5 V/div): H3-H5 hold 150-600 uV
  whatever the level, i.e. the floor of the measurement itself, about
  -55 to -65 dBc per harmonic, THD about 0.2 % at 0.4-1 Vrms. AVER 64
  lowered the noise (25 to 15 uV a bin) but not these spurs, at three
  times the time: HRES is the better choice. README has the numbers.

## [2.4.3]

Found on the real instrument (MSO5104, firmware 00.01.03), driven over the
network.

### Fixed
- **The vertical autoscale gave up on a trace that left the screen.**
  With the trace off the screen `:MEASure:ITEM? VPP` (and VMAX, VMIN)
  answer 9.9E37, and the loop stopped where it was: a level sweep kept
  0.2 V/div for a 2.83 Vpp top level, and a single measurement kept
  50 mV/div with a 196 mV offset (THD 35 %). The autoscale now works on
  the 1000-point screen record (`:WAVeform:MODE NORMal`, BYTE, about half
  a second): codes pinned at 0 or 255 mean off the screen, which zeroes
  the offset and opens the scale 2.5x; otherwise the scale and offset
  come from the trace itself. The `:MEASure` method stays as a fallback.
- **The automatic set-up could take a stale frequency.** `:MEASure`
  answered 1 kHz for a 386 Hz signal right after RUN. The frequency now
  comes from the screen record (FFT peak, needs 4 cycles and 8 points a
  cycle on screen), with the measurement as a fallback.
- `--help` crashed (a bare `%` in the `--state-file` help); a test now
  formats the whole help.

### Notes
- Over Ethernet a sweep step takes about 12 s on a Pi 3 (set-up 2 s,
  reading 0.5 s, analysis 9 s, most of it the sine fit). The 50 s steps
  seen before came from a lossy Wi-Fi link: delays of 4, 8 and 16 s are
  TCP retransmission back-off.

## [2.4.2]

### Fixed
- **A measurement could read the previous record.** Without averaging,
  the automatic set-up ended with RUN, a short sleep (0.3 s at 1 kHz) and
  STOP; at a deep memory the scope may not have finished a new frame in
  that time, and the RAW read returned the one before. The vertical
  autoscale used to hide it by keeping the scope running for a couple of
  seconds; the level sweep with the scale held (2.4.0) exposed it. Seen on
  the real instrument: the first level read the top level's record, the
  next five one and the same record. The set-up now takes a `:SINGle`
  capture and waits for it to finish (a STOP counts only once the scope
  was seen armed, or after the record's own length).
- **The level sweep checks every point against the level set.** A point
  that repeats the previous one to the last digit while the level moved
  is measured once more; one that still does, or whose fundamental is
  off the ratio the other levels keep by more than 25 %, is marked `?`,
  named in a note and left out of the verdicts. A divider or a device
  between generator and input changes that ratio for all levels alike,
  so it is not flagged.

## [2.4.1]

### Fixed
- **The vertical autoscale got stuck below a big signal.** A clipped
  signal measures no larger than the screen, so from a sensitive scale
  each round only went one 1-2-5 step up; after five rounds it stopped
  short. Seen on the real instrument: the level sweep fixed the scale at
  0.2 V/div (1.6 Vpp window) for a 2.83 Vpp top level. A signal that fills
  the screen now counts as an overrange and the scale jumps 2.5x; up to
  eight rounds.
- **Clipped sweep points no longer enter the verdicts.** Clipping makes
  harmonics of its own: on that sweep the top two levels clipped and H3
  and H5 read "grows faster than the level (slope 2)". They stay in the
  table (marked `!`, CSV/JSON field `clipped`) with a note naming them.
  The analysis result carries `clipped` and `adc_span` as flags, so code
  no longer has to read the translated warnings.

## [2.4.0]

### Changed
- **The level sweep holds the vertical scale by default.** It is set once,
  with the generator at the top level, and kept for every level. With the
  scale following the level (the 2.3.0 behaviour) everything referred to
  the ADC's full scale (quantisation, the converter's own errors) grows
  with the signal too, reads as slope ~1, and was blamed on the generator.
  Seen on the first real sweep: H2 to H10 all at about -61 dBc at
  0.1 Vrms, the flat skirt of an 8-bit quantisation floor. In the
  simulation, a clean generator through an 8-bit ADC: following the level,
  H3 "follows the level (slope 1.07)"; held, "belongs to the measurement
  (slope -0.23)". The old behaviour stays available (web: *Vertical
  scale: per level*; `--sweep-scale follow`), with a note under the
  verdicts saying what it does to them. A V/div typed in the measurement
  settings is used as the fixed scale.
- Each sweep point records the V/div it was measured at (table, CSV).

### Added
- **A progress dialog for every wait in the web interface**: a single
  measurement, the level sweep, analysing a file, connecting and
  disconnecting, loading a recording, reconnecting, switching language,
  restarting. A determinate bar while the record is read and across the
  sweep's levels, an indeterminate one where the duration is unknown, and
  the elapsed time. *Stop* ends a measurement or sweep (the generator is
  put back); *Continue in background* (or Esc) hides it while the job goes
  on. It appears after 250 ms, so quick requests do not flash it.
  Continuous measurement is deliberately left out: it never ends and its
  results must stay in view.
- `/api/state` reports `task` (measure, watch, sweep, file) and `task_id`.

## [2.3.0]

### Added
- **Level sweep: where a harmonic comes from.** The oscilloscope's own
  generator is stepped from one level to another, with the full automatic
  setup and a measurement at every step. Each harmonic's absolute level is
  fitted against the fundamental on log-log axes, and the slope says whose
  it is: ~0 the measurement (quantisation floor, crosstalk, the ADC), ~1
  the signal (the generator or the source, constant dBc), >1 a
  non-linearity that worsens with level. Harmonics lost in the noise at a
  level are marked and left out of the fit. This is the experiment that
  had to be done by hand to tell the generator's H2 from the instrument's
  own, now one button.
  - Web interface: a *Level sweep* card (generator, frequency, start/stop
    in Vrms, logarithmic steps, settling time) with a dBc chart, one
    sentence per harmonic, the table and CSV/JSON downloads; `/api/sweep`
    (POST to start, GET for the result), `/api/state` reports progress and
    `can_sweep`.
  - Command line: `--sweep-level START:STOP:STEPS`, `--gen-freq`,
    `--gen-source`, `--sweep-settle`; with `--out`, `<out>_sweep.csv` and
    `<out>_sweep.json`.
  - The generator is put back as it was afterwards, also when the sweep
    stops early or fails. After every generator command the SCPI error
    queue is read, so an instrument without the generator option (or one
    that refuses a level) gives a clear error instead of a wrong sweep.
- The simulation has a generator too, so a sweep runs without hardware,
  and `aK=` for a harmonic of fixed amplitude (`hK=` follows the level).
- `tests/test_sweep.py`: steps, verdicts, the SCPI the real driver sends
  (against the mock instrument, which now emulates `:SOURce` and
  `:SYSTem:ERRor?`), the web endpoints and the command line.

### Changed
- `webapp.AppState`: the measurement settings and the instrument setup are
  now `_plan()` and `_setup()`, shared by the measurement and the sweep.

## [2.2.3]

### Fixed
- **A Raspberry Pi 3 got the Pi 2 profile.** The RAM clamp put every
  machine under 1200 MiB on `pi2`, but a 1 GB board reports only ~920 MiB
  once the GPU has its share -- so the Pi 3 was held to 500,000 points.
  The clamp now starts below 800 MiB. Measured on a Pi 3 Model B: a full
  1,000,000-point analysis takes 1.6 s.
- The `pi3` profile's sine fit is 65,536 samples instead of 131,072: on the
  same Pi 3 the fit already takes 10 s at 65,536, and twice that per
  measurement is too slow.

### Added
- The web interface shows the running version next to its title, and
  `/api/state` reports it as `version` -- after an update or a restart the
  page itself says which release is serving it.

## [2.2.2]

### Fixed
- `deploy/install_pi.sh` deleted its own source when run from a clone in
  `/opt/rigol-thd` (the install directory): it removes the old package
  before copying the new one, so the copy then failed with
  `cp: cannot stat '/opt/rigol-thd/rigol_thd'`. It now refuses with a
  message that says where to clone instead.
- `deploy/install_pi.sh` and the `rigol-thd` launcher are executable again
  in the repository (they had lost the bit), so `./deploy/install_pi.sh`
  works from a clone.

## [2.2.1]

### Fixed
- **Restart from the web interface on Windows.** The restart thread closed
  the listening socket underneath `serve_forever()`, whose `select()` then
  failed with WinError 10038; the process died before the replacement was
  spawned, so the server went away and did not come back. The loop is now
  stopped with `shutdown()` and the main thread closes the port and
  respawns. Unix (`os.execv`) is unchanged.
- `platformsupport.config_base` joined a Unix path with `os.path`, which on
  Windows gave `/home/user\.config` when the platform was forced.
- `tests/test_platform.py`: the port probe's listener had a backlog of 1,
  so Windows refused the second probe. These three only showed up on a real
  Windows machine; the suite now passes there (9/9).

## [2.2.0]

### Added
- **A warning when the sample rate is too low for the band.** Every harmonic
  can sit comfortably under Nyquist while the record is still sampled too
  slowly: whatever the signal carries above fs/2 -- a 55 kHz switching
  supply, say -- folds back into the audio band and is indistinguishable
  from distortion there. An oscilloscope has no anti-alias filter, so the
  only defence is sampling fast enough to leave that content where it is.
  The report now says so, with the ratio, the top harmonic and Nyquist,
  below four times (`--oversample` aims for six). It showed up on a real
  measurement: 20 kSa/s for 20 harmonics of 386 Hz = 2.6x, and a spur
  cluster that had been sitting at 53-56 kHz appeared at 1.5-4.7 kHz
  instead, at -59 to -63 dBc.
- `tests/test_warnings.py` covers it, including that it is not confused with
  harmonics past Nyquist, and that the bundled data sets stay quiet.

## [2.1.2]

### Added
- Continuous integration (`.github/workflows/tests.yml`): the self-test and
  the whole suite on **Linux and Windows**, Python 3.9 and 3.13. The Windows
  jobs are the point -- the per-system code can only be forced into its
  Windows branches locally, and there it runs on the real thing.

### Changed
- The licence names its holder, and the packaging metadata carries the
  project's repository address.

### Fixed
- **"HRES averages=2" in the report header read as if the data had been
  averaged.** An MSO5000 keeps its `:ACQuire:AVERages` setting whatever the
  acquisition mode is, and HRES does not average acquisitions at all. The
  number is now printed only in AVERages mode, in all three reports (text,
  HTML, PDF).

## [2.1.1]

### Fixed
- **Clipping went unnoticed in WORD format, which is the default.** The
  check compared the reported ADC codes against the size of their container
  (`2^(8*itemsize)-1`, so 65535), but an MSO5104 asked for WORD puts codes
  that span the screen alone into those 16 bits. `cmax >= 65534` therefore
  never came true, however hard the signal clipped -- precisely the warning
  you need while driving an amplifier towards its limit. Clipping is now
  found three ways: the signal filling the vertical window, the ADC codes
  where they can be trusted (BYTE), and a flat-top test on the samples that
  needs nothing from the instrument and also catches a one-sided clip in the
  middle of the screen.
- **"only 0% of the ADC range is used"** came from the same assumption: a
  250 mVpp signal at 50 mV/div fills 63 % of the window and was reported as
  0 %. The figure now comes from the signal against the vertical window
  (V/div x 8 divisions), and the message says so.
- `tests/test_warnings.py`: both cases with the instrument's real numbers,
  the flat-top margin against a clean sine, and the four bundled data sets
  as the control group.

## [2.1.0]

### Added
- **Windows support.** The command line, the web interface, the desktop
  window and every report format run on Windows 10 and 11.
  - `rigol-thd.cmd` takes the same options as `./rigol-thd`, and
    `rigol-thd-web.cmd` starts the interface and a browser from a
    double-click.
  - `deploy/windows/install_task.ps1` registers a scheduled task (the
    counterpart of the systemd unit), optionally at boot as SYSTEM, and
    removes it again with `-Remove`.
  - Settings and extra languages live in
    `%APPDATA%\rigol-thd\`; `RIGOL_THD_STATE` still overrides it.
  - The PDF report finds the fonts Windows ships (Segoe UI, Calibri, Arial,
    Tahoma, Verdana), whose bold files are named differently from the Unix
    ones, so reports no longer fall back to Courier.
  - The desktop window asks Windows for the display scale and tells Tk about
    it, so it is neither blurred nor undersized at 125 % or 150 %.
  - A `README.md` section on installing, starting, automatic start-up, where
    the files are kept and what differs from Linux.
- `rigol_thd/platformsupport.py` gathers every per-system difference —
  configuration directory, font locations, memory detection, TCP keepalive,
  console encoding, DPI awareness and restarting — and each function takes
  the platform as an argument, so both branches are testable from either
  system.
- `tests/test_platform.py`: 51 checks over those branches -- including the
  whole Windows restart (spawn a replacement, exit, take the port back),
  driven on this machine with the platform forced to "win32", and a check
  that no module imports a Unix-only library.

### Fixed
- **The Restart button could not work on Windows.** `os.execv` there starts a
  new process rather than replacing the current one, mangles arguments
  containing spaces, and cannot run an installed `rigol-thd.exe` at all. The
  command is now built per platform, and on Windows the listening socket is
  closed and the replacement spawned explicitly.
- **A redirected report crashed on Windows** (`rigol-thd.cmd --demo clean >
  report.txt`): a redirected stream falls back to the console code page, which
  has no box-drawing characters, "±" or "µ". The output streams are switched
  to UTF-8 at start-up.
- The keepalive timings were never applied on Windows, which configures them
  through an ioctl rather than socket options; a pulled cable was noticed only
  after the operating system's own two hours.
- The hardware profile fell back to "desktop" on Windows because the memory
  size was read from `/proc/meminfo` only; it now comes from
  `GlobalMemoryStatusEx` there and from `sysconf` on macOS.
- An uploaded `.npy` is copied to a temporary file under a name every
  filesystem accepts; a name that is legal on Linux (`my:file.npy`) made the
  copy fail on Windows with "Invalid argument". The name the user chose is
  still what the error messages quote.
- On Windows the port is probed before it is bound. `SO_REUSEADDR` has to
  stay on, or a restart could not take the port back while the connection
  that asked for it is still in TIME_WAIT -- but on Windows that same option
  lets a second instance bind a port that is already being served, and the
  two then split the incoming connections. The second start now stops with
  "port ... is already being served by another program".

## [2.0.0]

### Added
- **PDF reports, with no extra packages.** `--format pdf` (now part of the
  default set), the `report.pdf` button in the web interface
  (`GET /api/download/pdf`), and the default format of **Save report...** in
  the desktop window.
  - `rigol_thd/pdfwriter.py` writes PDF 1.4 by hand: xref table, FlateDecode
    streams, and TrueType embedding as a subsetted CIDFontType2/Identity-H
    with a ToUnicode CMap, so accented characters survive anywhere.
  - `rigol_thd/pdfreport.py` lays the report out and draws the spectrum and
    the waveform as **vector** graphics straight from the measurement; a
    typical file is ~60 KB and prints sharply at any size.
  - With no TrueType font on the machine it falls back to the base-14 Courier
    and folds text to ASCII. `RIGOL_THD_FONT` / `RIGOL_THD_FONT_BOLD` point it
    at a font of your choice.
- **Translation layer** (`rigol_thd/i18n.py`). Every user-visible string is
  looked up by key; English (`en`) and Turkish (`tr`) ship with the package,
  435 keys each.
  - A new language is one JSON file dropped next to `settings.json`
    (`~/.config/rigol-thd/locales/`, or `/var/lib/rigol-thd/locales/` under
    the service) — no code change, no reinstall.
  - A user file whose name matches a built-in one is merged **over** it key by
    key, which is how to reword a single string without patching the package.
  - Missing keys fall back to English, so a half-finished translation still
    gives a working interface.
  - `--lang CODE`, `RIGOL_THD_LANG` and the stored setting, in that order of
    precedence; `--list-languages` prints what is installed and how complete
    each one is.
- **A language picker** in the top bar of the web interface and at the top of
  the desktop window's left-hand panel. It stores the choice, so a restart
  comes back in the same language. `GET /api/languages` and
  `POST /api/settings {"language": "..."}` are the endpoints behind it.
- `tests/test_i18n.py` (locale discovery, fallback, user overrides, coverage)
  and `tests/test_pdf.py` (structure of the generated PDF, the font-fallback
  path, the text actually extractable from the file).
- `tests/run_all.py` runs every suite in turn and prints one summary.

### Changed
- **The whole program is in English**: identifiers, comments, docstrings, the
  command-line help, the reports, both interfaces, the tests and the tools.
  The user-visible text now comes from the locale files, so the Turkish
  version is no longer the code — it is `tr.json`.
- The bundled data sets were renamed and regenerated: `temiz`/`amfi`/
  `kirpik`/`gurultulu` became `clean`/`amp`/`clipped`/`noisy`. Their titles
  and descriptions follow the selected language. The expected values are
  unchanged.
- `--format` now defaults to `txt,csv,json,pdf,png,html`.
- `tests/test_web_params.py` additionally checks that every `{{marker}}` in
  the page template resolves and that every shipped locale defines every key
  English does, so an untranslated new string fails the test.
- The documentation (`README.md`, `CHANGELOG.md`, `deploy/`, `examples/`) is
  English only. `/etc/default/rigol-thd` gained `LANG_OPT=`, and the installer
  creates `/var/lib/rigol-thd/locales/`.
- The hardware description ("…, 4 cores") is translated too.

### Fixed
- `webapp.analyze_file` named the uploaded file after its temporary copy, so
  an error about an NPY with no sample rate pointed at `rigol-thd-5667.npy`
  instead of the file the user picked.
- `i18n.has()` returned False for every key before a language had been
  selected; it now loads the default language first.
- A user locale file could not override a built-in one: the English strings
  were cached once at start-up and reused as the table itself.
- The demo descriptions stayed in the first language used, because the list
  was cached at module level without the language as part of the key.
- The chart axis labels in the browser showed their raw keys
  (`plot.frequency`, `plot.level`, `plot.time`).
- **A late block terminator killed a healthy link.** The trailing LF of a
  waveform block sometimes arrives after the data; the wait for it timed out
  and the transport declared the socket dead, although nothing was wrong with
  it. A timeout at that point is now tolerated (only a real socket error
  counts), and the LF that turns up later is skipped instead of being read as
  the answer to the next query. `tests/test_faults.py` covers it.
- **Disconnect did not stop a continuous measurement.** The worker thread kept
  measuring on the closed link, reconnected on its own, and went on publishing
  results after the user had disconnected. `disconnect()` now signals the
  worker and waits for it. `tests/test_faults.py` covers it.
- A waveform containing NaN or infinity ended in "cannot convert float NaN to
  integer" from deep inside the FFT; it is now a clear message naming how many
  samples are bad.
- A signal with no fundamental (pure DC, a dead probe) was reported as a
  three-figure THD with no hint that the number is meaningless. The report now
  carries a warning when the fundamental is below 5 % of the AC RMS.
- `GET /api/download/png` answered `500` instead of `503` when matplotlib was
  missing or unusable.
- The desktop window ignored the hardware profile, so on a Raspberry Pi it
  could try to read 200 M points and run out of memory. `--profile` now
  applies to the memory depth, the read size and the sine-fit limit there too.

## [1.2.0]

### Added
- **Data sets shipped with the package** (`rigol_thd/data/`): the whole
  program runs with no oscilloscope. `--demo`, `--list-demos`, the
  `demo:<name>` address and a data-set menu in the web interface. Four
  recordings.
  - They are stored as the raw ADC codes the instrument returns, and go
    through the same code→volt conversion the real driver uses.
  - The expected THD values were produced **independently** of the FFT path,
    by integrating the Fourier series directly over one cycle.
  - The seeds are fixed; `tools/make_demo_data.py` reproduces them bit for
    bit.
- **Recovery from broken transfers**: per-block retries (`--retries`, default
  2), reconnection and protocol resynchronisation. In RAW mode the transfer
  resumes at the interrupted block rather than starting over.
- After every recovery the scale factors (`xinc/yinc/yorigin/yreference`) are
  read again and compared; if they moved, the measurement is abandoned rather
  than stitching two different captures together.
- `--max-fail`: a limit on consecutive failed measurements in `--watch` mode.
  The waits grow (1×…16× the interval, at most 60 s) and go back to normal
  when the link returns.
- The oscilloscope settings are applied again when an instrument comes back
  after a power cut.
- `SO_KEEPALIVE` and TCP keepalive: a dead link is no longer waited on
  forever.
- A link-warning strip, a **Reconnect** button and the `/api/reconnect`
  endpoint in the web interface.
- `transfer_recoveries` and `reconnects` in the metadata, written to the JSON
  and CSV output as well.
- `tests/mock_mso5000.py`: a fake MSO5000 SCPI server that can inject faults
  (close, TCP RST, short block, hang, stream slip).
- `tests/test_faults.py` and `tests/test_demo.py`; `--selftest` now checks the
  data sets too.
- **Every measurement parameter the command line takes can be set from the
  web interface**: an advanced-settings panel (instrument setup, analysis,
  dropout recovery, continuous measurement) and analysis from a file. All of
  it is stored permanently.
- `POST /api/upload`: analysing a `.csv` / `.npy` file picked in the browser
  (what `--from-csv` / `--from-npy` / `--fs` do), 64 MB at most.
- A **Restart** button and `POST /api/restart` in the web interface: the
  program re-executes itself with `os.execv` (the PID does not change, so it
  is independent of systemd's `Restart=` policy) and the page refreshes once
  the server is back. `--no-restart` turns it off (the endpoint then returns
  `403`).
- `tests/test_web_params.py` (does every option have a control?) and
  `tests/test_web_apply.py` (does a value sent really change the result?).
- `tests/test_restart.py`: the restart really applies to the process, and
  `--no-restart` really disables it.

### Fixed
- Every `OSError` is now wrapped in `ScopeError`/`ScopeLinkError`; raw
  `BrokenPipeError` / `ConnectionResetError` used to leak to callers.
- File upload hung in the web interface: `do_POST` consumed the request body
  as JSON and `/api/upload` then tried to read the same body again.
- `--sim "h3=-60"` (without the leading `sim:`) silently ignored the
  parameters; it is now accepted, and an invalid parameter is an explicit
  error.

## [1.1.0]

### Added
- The oscilloscope's IP address can be set from the web interface; the
  address and the measurement settings are stored permanently
  (`rigol_thd/settings.py`, written atomically).
- A list of recently used addresses and a "connect at start-up" option.
- Raspberry Pi appliance mode: hardware profile detection, a systemd service,
  `deploy/install_pi.sh`.

### Fixed
- The `--profile` limits are applied even when `--auto` is not used.
- Engineering-unit formatting in the web interface was wrong for whole
  numbers (1000 Hz → "1 Hz").
- Aspect-ratio feedback in the chart heights.

## [1.0.0]

- First release: THD (F/R), THD+N, SINAD, SNR, ENOB, SFDR, the harmonic and
  spur tables, the noise floor.
- Two independent methods: an FFT (windowed, Parseval-consistent) and a
  least-squares harmonic sine fit in the time domain.
- Command line, a Tkinter window, a web interface that needs no matplotlib,
  and a Python API.
- Reports: txt, csv, json, png, html; a trend log.
