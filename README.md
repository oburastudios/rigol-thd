# rigol-thd

**Harmonic distortion measurement for Rigol MSO5000 series oscilloscopes**

[![tests](https://github.com/oburastudios/rigol-thd/actions/workflows/tests.yml/badge.svg)](https://github.com/oburastudios/rigol-thd/actions/workflows/tests.yml)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Dependencies](https://img.shields.io/badge/core%20dependency-numpy%20only-orange)](requirements.txt)

Reads a deep-memory waveform from an MSO5074 / 5102 / **5104** / 5204 / 5354
over SCPI and works out the harmonic distortion figures: **THD (F and R),
THD+N, SINAD, SNR, ENOB, SFDR**, a harmonic table (amplitude, dBc, %, phase),
a spur list, the noise floor and its density.

![Web interface](examples/example_web.png)

<sub>The screenshot comes from the `amp` data set that ships with the package;
the single command below gives you the same thing.</sub>

## Try it without an oscilloscope

Four recordings with documented expected values come with the package, so the
whole path — analysis, reports, web interface — runs with no hardware at all:

```bash
git clone https://github.com/oburastudios/rigol-thd.git && cd rigol-thd
pip install numpy
./rigol-thd --demo                       # measure a bundled recording
./rigol-thd --list-demos                 # which recordings are there?
./rigol-thd --web 8080 --scope demo:amp --connect
```

The last command opens in a browser: **http://localhost:8080**

With an oscilloscope on the bench the only difference is the address:

```bash
./rigol-thd --scope 192.168.1.50 --auto
```

## Highlights

- **Two independent methods** — a windowed FFT and a least-squares harmonic
  sine fit in the time domain. Each checks the other; the gap between them
  says something about how much to trust the measurement.
- **Accuracy that was measured** — on signals of known THD the deviation is
  0.00 %. The expected values come from a method *independent* of the analysis
  path (a direct Fourier integral), so nothing here grades its own homework.
- **Survives broken transfers** — when a transfer drops the link is rebuilt
  and the read continues from the block it stopped at; incomplete data is
  never analysed.
- **PDF reports with no extra packages** — the writer is part of the package,
  the charts are vector graphics, and the font is embedded, so a report
  prints the same on a Raspberry Pi as on a workstation.
- **Any language from a file** — English and Turkish ship with it; dropping
  one JSON file into a directory adds another, with no code change.
- **Raspberry Pi appliance mode** — runs as a systemd service on boards as old
  as a Pi 2 and tunes itself to the hardware. The web interface does not need
  matplotlib.
- **Linux, Windows and macOS** — one code base, with the per-system
  differences (where settings live, fonts, keepalive timings, restarting)
  gathered in a single module. Windows gets a double-click launcher and a
  scheduled task in place of the systemd unit.
- **Frequency response** — the built-in generator steps through a range,
  two channels read the device's input and output: gain and phase against
  frequency, the -3 dB corners, as a chart, a table and files.
- **Four ways to use it** — command line, desktop window, web interface and a
  Python API. The analysis core asks for `numpy` and nothing else.

---

## Contents

- [Installation](#installation)
- [Starting the program](#starting-the-program)
- [Connecting](#connecting)
- [Running without an oscilloscope](#running-without-an-oscilloscope)
- [Reports](#reports)
- [Language](#language)
- [Behaviour when a transfer breaks](#behaviour-when-a-transfer-breaks)
- [Graphical interfaces](#graphical-interfaces)
- [Raspberry Pi appliance mode](#raspberry-pi-appliance-mode)
- [Windows](#windows)
- [Command line](#command-line)
- [Python API](#python-api)
- [Level sweep: where a harmonic comes from](#level-sweep-where-a-harmonic-comes-from)
- [Frequency response: gain against frequency](#frequency-response-gain-against-frequency)
- [How low you can go with an MSO5104](#how-low-you-can-go-with-an-mso5104)
- [The two analysis methods](#the-two-analysis-methods)
- [What the metrics mean](#what-the-metrics-mean)
- [Output files](#output-files)
- [Troubleshooting](#troubleshooting)
- [SCPI commands used](#scpi-commands-used)
- [Project layout](#project-layout)
- [Development and testing](#development-and-testing)

---

## Installation

The analysis core needs `numpy` and nothing else. On Debian, Ubuntu and
Raspberry Pi OS, install it from apt — building it with pip on a Pi takes
hours:

```bash
sudo apt install python3-numpy
```

Anywhere else:

```bash
pip install numpy
```

Optional extras, each only for one thing:

| Package | What it adds | Install |
|---|---|---|
| `matplotlib` | PNG charts and the desktop window | `pip install matplotlib` |
| `tkinter` | the desktop window | `sudo apt install python3-tk` (bundled on Windows/macOS) |
| `pyvisa` + `pyvisa-py` | USB and VISA connections (not needed over LAN) | `pip install pyvisa pyvisa-py` |

The text, CSV, JSON, HTML **and PDF** reports and the whole web interface work
with numpy alone.

Unpack the archive and you can run it from where it is — the launcher in the
project directory needs no installation:

```bash
tar -xzf rigol-thd-2.1.0.tar.gz && cd rigol-thd
```

```bash
./rigol-thd --demo
```

To install it onto the system instead, so that `rigol-thd` works from
anywhere:

```bash
pip install -e .
```

Every command below is written as `./rigol-thd`; with a system install, drop
the `./`. On Windows it is `rigol-thd.cmd` instead, and the whole set-up is in
[Windows](#windows).

---

## Starting the program

There are four ways to run it, and a fifth for a Raspberry Pi that should come
up by itself.

### 1. With no oscilloscope — the quickest look

```bash
./rigol-thd --demo
```

Measures a recording that ships with the package and prints the full report.
To see which recordings there are:

```bash
./rigol-thd --list-demos
```

To check the analysis core against signals of known THD:

```bash
./rigol-thd --selftest
```

### 2. The web interface

With bundled data, no hardware involved:

```bash
./rigol-thd --web 8080 --scope demo:amp --connect
```

With a real instrument:

```bash
./rigol-thd --web 8080 --scope 192.168.1.50 --connect
```

Then open **http://localhost:8080** — or `http://<this-machine-ip>:8080` from
a phone or another computer on the same network. The address does not have to
be on the command line: type it into the box at the top of the page and press
**Connect**, and it is remembered.

The interface has no authentication. On a network you do not trust, keep it
local and connect over an SSH tunnel:

```bash
./rigol-thd --web 8080 --bind 127.0.0.1 --no-restart
```

```bash
ssh -L 8080:localhost:8080 user@<that-machine>
```

### 3. The desktop window

```bash
./rigol-thd --gui
```

Needs `tkinter` and `matplotlib`. Press **Simulation** to try it without
hardware.

### 4. The command line

A fully automatic measurement — timebase, memory depth and vertical
sensitivity are all set for you:

```bash
./rigol-thd --scope 192.168.1.50 --ch 1 --auto
```

The same thing, with reports written out (PDF, PNG, HTML, TXT, CSV, JSON):

```bash
./rigol-thd --scope 192.168.1.50 --auto --out report
```

Just the PDF:

```bash
./rigol-thd --scope 192.168.1.50 --auto --out report --format pdf
```

### 5. As a service on a Raspberry Pi

```bash
sudo ./deploy/install_pi.sh
```

The script installs numpy from apt, copies the program to `/opt/rigol-thd`,
creates the service user, writes `/etc/default/rigol-thd` and enables the
systemd unit, then prints the address to open. From then on the box comes up
on its own at every boot.

```bash
sudo systemctl status rigol-thd
```

```bash
journalctl -u rigol-thd -f
```

Port, bind address, performance profile and language live in
`/etc/default/rigol-thd`; after editing it:

```bash
sudo systemctl restart rigol-thd
```

### Choosing the language

For a single run:

```bash
./rigol-thd --demo --lang tr
```

For everything in this shell:

```bash
export RIGOL_THD_LANG=tr
```

In the web interface and the desktop window there is a language picker, and
what you choose there is stored and used from then on. See
[Language](#language) for adding one of your own.

---

## Connecting

| Interface | What to give it | Package needed |
|---|---|---|
| LAN (recommended) | `192.168.1.50` or `192.168.1.50:5555` | none — a raw TCP socket |
| LAN (VISA) | `TCPIP0::192.168.1.50::INSTR` | `pyvisa` |
| USB | `USB0::0x1AB1::0x0515::MS5A000000000::INSTR` | `pyvisa` + `pyvisa-py` |
| Simulation | `--sim` or `--sim "sim:f0=1000,h3=-55"` | none |
| Bundled recording | `--demo` or `demo:amp` | none — it ships with the package |

The IP address is on the instrument under **Utility → IO Setting → LAN Conf**.
Over LAN the raw-socket path is the fastest and needs no VISA installation at
all.

```bash
./rigol-thd --scope 192.168.1.50 --auto          # raw socket
./rigol-thd --scope TCPIP0::192.168.1.50::INSTR --auto
./rigol-thd --scope "USB0::0x1AB1::0x0515::MS5A000000000::INSTR" --auto
```

---

## Running without an oscilloscope

With no instrument to hand the whole program — analysis, reports, web
interface, continuous measurement — still runs. There are three ways:

| Way | What it does | When |
|---|---|---|
| `--demo [NAME]` | reads a **recording shipped with the package** | checking an installation, demos, regression |
| `--sim [SPEC]` | **generates** a signal with the parameters you give | trying one particular scenario |
| `--from-csv` / `--from-npy` | reads a recording of yours | data captured elsewhere |

### The bundled data sets

Four recordings come with the package (`rigol_thd/data/`, ~320 KiB in total).
They are stored as the **raw ADC codes** the oscilloscope returns and go
through the same conversion the real driver uses
(`V = (code − yorigin − yreference) × yincrement`), so they exercise the
code→volt path as well as the analysis.

| Name | What it is | Expected THD_F |
|---|---|---|
| `clean` | A low-distortion 1 kHz sine, HRES + 16× averaging, WORD | 0.00723 % |
| `amp` *(default)* | A typical class A/B output, h2/h3 dominated, 50 Hz hum, **f0 = 997.3 Hz** | 0.26319 % |
| `clipped` | A 2 Vpk sine clipped at 1.75 V | 5.39673 % |
| `noisy` | No averaging, no HRES, 8-bit BYTE format, noise + hum | 0.48227 % |

```bash
./rigol-thd --list-demos                 # the list, with descriptions
./rigol-thd --demo                       # the default one (amp)
./rigol-thd --demo clipped --harmonics 40
./rigol-thd --demo clean --out report    # txt/csv/json/pdf/png/html
./rigol-thd --demo noisy --watch 2 --count 5
./rigol-thd --web 8080 --scope demo:amp  # the web interface, on bundled data
```

In the web interface the data set is picked from the drop-down in the top bar;
choosing one connects immediately and prints its description and expected
value on screen.

**Where do the expected values come from?** From a **direct Fourier integral**
over one cycle of each data set's ideal (noise-free, unquantised) form. The
reference is therefore independent of the FFT path under test — the analysis
is checked against a separate method, not against its own generator.

**THD depends on how many harmonics you count.** On a clipped wave the
difference is large enough to see, so the expected values are kept as a table
and the interface shows the one that matches the harmonic count in use:

| `clipped` | 5 harmonics | 10 | 20 | 40 |
|---|---|---|---|---|
| expected THD_F | 5.24181 % | 5.35916 % | 5.39673 % | 5.39963 % |

### Verifying

```bash
python3 -m rigol_thd --selftest    # analysis + the data sets
python3 tests/run_all.py           # every test suite, one after another
```

The data sets have fixed seeds and `python3 tools/make_demo_data.py`
reproduces them bit for bit.

### From Python

```python
from rigol_thd.demo import load_demo, list_demos, DemoScope
from rigol_thd import analyze

fs, v, meta = load_demo("amp")
print(analyze(v, fs, meta=meta).thd_f_pct)

with DemoScope("demo:clipped") as sc:     # behaves like an MSO5000
    fs, v, meta = sc.read_waveform(1)
```

---

## Reports

Every measurement can be written out in eight formats; `--format` takes a
comma-separated list and the default is `txt,csv,json,pdf,png,html`.

```bash
./rigol-thd --demo amp --out run/run1                     # the default set
./rigol-thd --demo amp --out run/run1 --format pdf        # PDF only
./rigol-thd --demo amp --out run/run1 --format pdf --limit 0.5
```

### The PDF report

The PDF report is produced by the package itself — there is no reportlab, no
LaTeX, no headless browser, and nothing to install on a Pi where `pip` is
often locked down anyway (PEP 668).

- **Vector charts.** The spectrum and the waveform are drawn as PDF path
  operators straight from the measurement, so they stay sharp at any zoom and
  the whole file is around 60 KB.
- **An embedded font.** A TrueType font found on the machine is subsetted
  (only the glyphs actually used) and embedded, so accented characters survive
  wherever the file is opened. The writer looks in the usual system font
  directories and in matplotlib's bundled DejaVu; `RIGOL_THD_FONT` and
  `RIGOL_THD_FONT_BOLD` point it somewhere else. With no font anywhere it
  falls back to the PDF base-14 Courier and folds text to ASCII, which is
  ugly but always readable.
- **Page 1** carries the headline numbers, the spectrum and the waveform;
  the harmonic table, the spurs and any warnings follow on as many pages as
  they need. With `--limit` a PASS/FAIL box is added.
- **Language.** Every label follows the selected language, so
  `--lang tr --format pdf` gives a Turkish report.

Examples of both are in [`examples/`](examples/):
[`example_report.pdf`](examples/example_report.pdf) and
[`example_report_tr.pdf`](examples/example_report_tr.pdf).

In the web interface the first download button is **report.pdf**
(`GET /api/download/pdf`); in the desktop window **Save report...** defaults
to `.pdf`.

---

## Language

The interface and the reports are translated; the command-line `--help` text
stays English.

```bash
./rigol-thd --list-languages        # what is installed
./rigol-thd --demo --lang tr        # a single run in Turkish
RIGOL_THD_LANG=tr ./rigol-thd --web # the environment variable
```

In the web interface the picker sits in the top bar next to **Restart**; in
the desktop window it is at the top of the left-hand panel. Either one stores
the choice in `settings.json`, so the next start — and a restart from the
button — comes back in the same language.

The language is settled in this order: `--lang`, then `RIGOL_THD_LANG`, then
what is stored in `settings.json`, then English.

### Adding a language

A locale file is a flat JSON object of key → text. Copy the English one, fill
it in, and drop it next to `settings.json`:

```bash
mkdir -p ~/.config/rigol-thd/locales                        # on a Pi:
                                                            # /var/lib/rigol-thd/locales
cp rigol_thd/locales/en.json ~/.config/rigol-thd/locales/fr.json
$EDITOR ~/.config/rigol-thd/locales/fr.json
./rigol-thd --list-languages        # fr is now on the list
./rigol-thd --demo --lang fr
```

The file name is the language code. `_meta` names the language; everything
else is a string the program shows:

```json
{
  "_meta": {"code": "fr", "name": "Français", "english_name": "French",
            "number_locale": "fr-FR"},
  "app.name": "THD meter",
  "cli.points_read": "{n} points read at {rate}"
}
```

- `{placeholders}` are `str.format` fields — keep the names, move them where
  the sentence needs them.
- `number_locale` is the BCP 47 tag the browser formats numbers with
  (`fr-FR` → `1 234,5`).
- Anything you leave out falls back to English, so a half-finished file still
  gives a working interface. `--list-languages` prints how complete each one
  is.
- A file whose name matches one that ships with the package (`en.json`,
  `tr.json`) is merged **over** it key by key, which is the easy way to reword
  a single string without patching the package.

---

## Behaviour when a transfer breaks

A deep-memory read of 10 M points is ~20 MB; over LAN that takes seconds, and
in those seconds a cable, a switch or the instrument itself can interrupt it.
Rather than quietly producing a wrong answer, the program either recovers or
fails loudly.

### The rule: incomplete data is never analysed

The waveform is read in blocks, each addressed with `:WAVeform:STARt/STOP`,
and an IEEE 488.2 block announces its own length up front. A block that
arrives short is rejected whole — half a block is never written into the
array. So a THD figure computed from a transfer that broke without anyone
noticing cannot happen.

### What happens, and what is done

| Situation | Behaviour |
|---|---|
| The link closes mid-transfer | the block is dropped, the socket is reopened, the read resumes **at that block** |
| The cable is pulled (TCP RST) | the same: reconnect and carry on where it stopped |
| A block arrives short, link still up | timeout → the stream is resynchronised → the block is asked for again |
| Extra or junk bytes (stream slip) | the block header is validated, an error is raised, the buffer is drained, the read is retried |
| The instrument stops answering | an error once `--timeout` expires; `SO_KEEPALIVE` stops it waiting forever |
| The instrument powers off / leaves the network | reconnection is retried with growing delays (up to `--max-fail`) |
| The instrument comes back | it is reconnected **and the oscilloscope settings are applied again** (a power cut may have reset them) |
| The retries run out | the measurement fails, and the message says how many points it managed |

In RAW mode the instrument is stopped before the read, so the memory contents
are frozen and resuming at the interrupted block rather than from the start is
safe. Even so, after every recovery the scale factors (`xinc`, `yinc`,
`yorigin`, `yreference`) are read again and compared. If they moved, the
acquisition changed: the measurement is abandoned rather than stitching pieces
of two different captures together.

### Settings

```bash
./rigol-thd --scope 192.168.1.50 --auto --retries 4      # 4 tries per block (default 2)
./rigol-thd --scope 192.168.1.50 --auto --retries 0      # recovery off, stop at the first error
./rigol-thd --scope 192.168.1.50 --auto --watch 10 --max-fail 20
```

- `--retries N` — how many times a broken block is retried (default 2).
- `--max-fail N` — in `--watch` mode, how many consecutive failed
  **measurements** to accept before giving up (default 10, `0` = never). The
  waits grow 1×, 2×, 4×, 8×, 16× the interval, at most 60 s, and go back to
  normal as soon as the link returns.

Continuous measurement (`--watch`, and **Continuous** in the web interface)
does not stop at a single dropout: the error is reported, the link recovers
and measuring goes on.

### In the web interface

When something breaks, a yellow **link warning** strip and a **Reconnect**
button appear in the header; the strip counts consecutive failed
measurements, recovered transfers and reconnections. If a recovery succeeded
quietly, the result says that it was computed from complete data.

Every measurement carries `transfer_recoveries` and `reconnects` in its
metadata, and both are written to the JSON and CSV output, so measurements
taken over a troubled network can be told apart afterwards.

---

## Graphical interfaces

### The desktop window

```bash
./rigol-thd --gui
```

- Type the address and press **Connect** (or **Simulation** to try it with no
  hardware).
- The left-hand panel sets the language, channel, acquisition type, cycle and
  harmonic counts, window and measurement band.
- **Single measurement** measures once, **Continuous** repeats at the given
  interval. Measuring runs on its own thread, so the window stays responsive
  while deep memory is being read and the progress bar fills.
- Tabs: **Charts** (spectrum + waveform + harmonic bars, with the zoom
  toolbar), **Harmonics** (the table) and **Report** (the full text report).
- **Save report...** writes PDF / HTML / CSV / JSON / TXT / PNG.

### The web interface

`--web` needs no matplotlib: it draws the charts into a `<canvas>` in the
browser and loads nothing from outside, so it works on a lab network with no
internet. It follows the light and dark theme:

![Web interface — dark theme](examples/example_web_dark.png)

And it follows the selected language:

![Web interface — Turkish](examples/example_web_tr.png)

#### Every parameter is in there

Every measurement parameter that the command line takes can also be set from
the web interface. The common ones are in **Measurement settings** at the top;
the rest are under **Advanced settings — every option the command line has**
(click to open). Hovering a field shows the command-line option it stands for
and what it does; a field left empty means "use the default (or the hardware
profile)".

![Web interface — advanced settings](examples/example_web_advanced.png)

| Advanced group | The options it covers |
|---|---|
| Instrument setup | `--auto`, `--oversample`, `--vdiv`, `--no-autoscale`, `--probe`, `--max-mem`, `--mode`, `--fmt`, `--points` |
| Analysis | `--kaiser-beta`, `--exclude F1:F2`, `--sinefit-max` |
| Link and dropout recovery | `--timeout`, `--retries`, `--max-fail` |
| Analysis from a file | `--from-csv`, `--from-npy`, `--fs` |
| Continuous measurement | `--count`, `--trend` |

**Save settings** stores all of it permanently
(`~/.config/rigol-thd/settings.json`); if there are stored advanced settings
the panel opens by itself.

**Analysis from a file** is what `--from-csv` / `--from-npy` / `--fs` look
like in the interface: pick a `.csv` or `.npy` file from your computer, press
**Analyse the file**, and it is sent to the server as it is
(`POST /api/upload`, 64 MB at most) and run through the same analysis chain.
No oscilloscope is involved. If the CSV has a time column the sample rate is
taken from it; otherwise fill in **Sample rate**.

Only the options that start the server (`--web`, `--bind`, `--connect`,
`--profile`, `--state-file`) and the output options (`--out`, `--format`) have
their own controls instead: the address box, the **Simulation** button, the
bundled-data menu, the language picker, the theme button and the download
buttons at the foot of the page.

Two tests keep this honest: `tests/test_web_params.py` checks that every
command-line option has something in the interface, and
`tests/test_web_apply.py` checks that a value sent from the interface really
changes the result (or the SCPI commands that go to the instrument).

#### Restarting

The **Restart** button in the top bar starts the program over: a running
measurement stops, the oscilloscope link is closed, the settings are read from
disk again and, if `--connect` was given, the link is rebuilt. It asks for
confirmation; the page then waits for the server to come back and refreshes
itself (typically under a second on a local network).

The process re-executes itself with `os.execv`, so **the PID does not change**.
In practice that means systemd does not count it as a restart, so the button
works regardless of the `Restart=` policy — there is no need to touch
`Restart=on-failure` in `deploy/rigol-thd.service`.

The only thing lost is the last unsaved measurement; the settings in
`~/.config/rigol-thd/settings.json` and the trend CSV are kept.

> **Security.** The web interface has no authentication. Anyone who can reach
> it can restart the service. On a network you do not trust, turn the button
> off with `--no-restart` (the endpoint then returns `403`), or do what is
> recommended anyway: bind it to `--bind 127.0.0.1` and use an SSH tunnel.

```bash
# without the restart button
rigol-thd --web --no-restart
```

---

## Raspberry Pi appliance mode

The program can be installed on a Pi and turned into a measurement box that
starts by itself at boot. You reach the interface with a browser from a phone
or a laptop; the Pi needs no screen.

```bash
git clone https://github.com/oburastudios/rigol-thd.git /tmp/rigol-thd   # or copy the directory to the Pi
cd /tmp/rigol-thd
sudo ./deploy/install_pi.sh
```

The install script installs `python3-numpy` from apt, copies the program to
`/opt/rigol-thd`, creates an unprivileged service user called `rigolthd`,
writes the `/etc/default/rigol-thd` settings file, and enables and starts the
systemd service. At the end it prints the address to open.

**The oscilloscope's IP address is set from the web interface** — no SSH, no
file editing. Type it into the box at the top and press **Connect**; it is
saved in `/var/lib/rigol-thd/settings.json` and never asked for again. Tick
**connect at start-up** next to it and the service connects to that address
every time it starts — plugging the Pi in is then enough.

**Save settings** also makes the current measurement settings permanent
(channel, cycles, harmonics, window, band limits, THD limit, interval), and
the interface comes back with them next time. Addresses you used before stay
in the drop-down.

```bash
journalctl -u rigol-thd -f            # the log
```

Where the settings file lives can be changed with `--state-file` or the
`RIGOL_THD_STATE` environment variable. Run outside the service it is
`~/.config/rigol-thd/settings.json`. A `--scope` on the command line overrides
the stored address, for when you want to force one.

To try it by hand, without the service:

```bash
rigol-thd --web                       # http://<pi-ip>:8080/
rigol-thd --web 8000 --scope 192.168.1.50 --connect
```

The web interface **does not need matplotlib** — the charts are drawn in the
browser with `<canvas>` and the Pi only produces numbers. The page loads
nothing from outside, so it works on a lab network with no internet. Results
can be downloaded from the same page as PDF / TXT / CSV / JSON / spectrum /
waveform.

`/etc/default/rigol-thd` holds the port, the bind address, the performance
profile and the language (`LANG_OPT=--lang tr`); extra locale files go in
`/var/lib/rigol-thd/locales/`.

> **Security:** the interface has no authentication. The default
> `BIND=0.0.0.0` is open to everyone on the local network. On a network you do
> not trust, set `BIND=127.0.0.1` and connect over an SSH tunnel:
> `ssh -L 8080:localhost:8080 pi@<pi-ip>`

### Tuning itself to the hardware

At start-up `/proc/device-tree/model` is read and the record length, the
sine-fit size and the chart resolution are capped to suit the board.
`--profile` picks one by hand (`pi1, pi2, pi3, pi4, desktop`).

| Profile | Hardware | Points at most | Sine fit |
|---|---|---|---|
| `pi1` | Pi 1 / Zero (ARMv6) | 250 k | off |
| `pi2` | Pi 2 (Cortex-A7 ×4) | 500 k | 65,536 samples |
| `pi3` | Pi 3 / Zero 2 | 1 M | 65,536 samples |
| `pi4` | Pi 4 / 5 / CM4 | 5 M | 262,144 samples |
| `desktop` | PC | 10 M | 262,144 samples |

To measure the real times on your own hardware — no oscilloscope needed:

```bash
rigol-thd --benchmark
```

### Notes for a Pi 2

- The profile is detected as `pi2`. A typical measurement is small anyway:
  points ≈ *cycles × oversampling × harmonics*, so with the defaults
  150 × 6 × 20 = **18,000 points**, and that is **independent of f0** — the
  same at 1 kHz as at 1 MHz. You only approach the cap by raising `--cycles`
  a long way.
- Measured analysis times (on this machine, x86; expect roughly 20–30× that on
  a Pi 2, and run `--benchmark` there for a real figure):

  | Cycles | Points | Fit off | Fit on |
  |---|---|---|---|
  | 150 (default) | 18,000 | 0.004 s | 0.07 s |
  | 500 | 60,000 | 0.006 s | 0.24 s |
  | 1000 | 120,000 | 0.011 s | 0.27 s |
  | 4000 | 480,000 | 0.041 s | 0.25 s |

  So on a Pi 2 a default measurement stays around 1–2 seconds and the heaviest
  case around 5–8. The sine fit is bounded by `sinefit_max`, so it does not
  grow with the record length.
- **Install numpy from apt** (`sudo apt install python3-numpy`). Building
  numpy with pip on a Pi 2 takes hours; the install script uses apt for
  exactly this reason.
- No pip install is needed: the program runs from `/opt/rigol-thd` through
  `PYTHONPATH`, and numpy is its only dependency.
- The Pi 2's ethernet runs over USB 2.0 at 100 Mbit. A 500,000-point read in
  WORD format is 1 MB, about 0.2 s — not the bottleneck.
- Attaching a screen and running Chromium in kiosk mode is **not**
  recommended; a browser is heavy on a Pi 2. Open the interface from a phone
  or a laptop instead.
- In continuous mode, do not go below a 5-second interval.
- The settings live under `/var/lib/rigol-thd/`, so re-running the install
  script does not wipe the oscilloscope address or the measurement settings.
- The unit file caps BLAS threads at 2 (`OPENBLAS_NUM_THREADS`), so the
  interface keeps answering while the analysis runs.

---

## Windows

Everything runs on Windows 10 and 11: the command line, the web interface, the
desktop window, every report format including the PDF, and the bundled data
sets. The one part with no Windows counterpart is the systemd service, and a
scheduled task takes its place.

### Installing

1. Install **Python 3.9 or newer** from
   [python.org/downloads/windows](https://www.python.org/downloads/windows/)
   and tick **"Add python.exe to PATH"** in the installer. The Microsoft Store
   build works too.
2. Install numpy, and matplotlib as well if you want the PNG charts and the
   desktop window:

   ```bat
   py -3 -m pip install numpy matplotlib
   ```

3. Unpack `rigol-thd-2.1.0.tar.gz` (File Explorer opens `.tar.gz` on Windows
   11; on 10 use 7-Zip) and open the folder that comes out of it.

`tkinter`, which the desktop window needs, is part of the python.org
installer — there is nothing to install for it.

### Starting it

| What you want | What to do |
|---|---|
| The web interface, browser and all | double-click **`rigol-thd-web.cmd`** |
| The web interface on another port | `rigol-thd-web.cmd 9000` |
| Anything else | `rigol-thd.cmd --demo clean`, `rigol-thd.cmd --gui`, `rigol-thd.cmd --scope 192.168.1.50` |
| Without the launcher | `py -3 -m rigol_thd --web 8080` |
| Installed with pip | `pip install -e .`, then `rigol-thd --web 8080` |

`rigol-thd.cmd` takes exactly the same options as `./rigol-thd` does on Linux:
every example in this README works with `./rigol-thd` replaced by
`rigol-thd.cmd`.

The launcher looks for the `py` launcher first and then for `python.exe` on
the PATH; if neither is there it says so instead of failing silently.

When the interface is started with `--bind 0.0.0.0`, Windows Firewall asks
once whether Python may accept incoming connections. Answering "no" leaves the
page reachable from the computer itself
([http://127.0.0.1:8080/](http://127.0.0.1:8080/)) — which is also what
`rigol-thd-web.cmd` uses, since **the interface has no password**.

### Starting automatically

`deploy\windows\install_task.ps1` registers a scheduled task, the Windows
equivalent of the systemd unit used on a Pi:

```bat
powershell -ExecutionPolicy Bypass -File deploy\windows\install_task.ps1 -Port 8080
```

| Option | Meaning |
|---|---|
| `-Port 8080` | the port to listen on |
| `-Bind 0.0.0.0` | allow access from the network (see the warning above) |
| `-Scope 192.168.1.50` | connect to that instrument at start-up |
| `-AtStartup` | run at boot as SYSTEM instead of at logon (needs an elevated PowerShell) |
| `-Remove` | delete the task again |

The task restarts the program if it stops, every minute. Start, stop and
inspect it like any other:

```powershell
Start-ScheduledTask -TaskName 'rigol-thd web'
Stop-ScheduledTask  -TaskName 'rigol-thd web'
Get-ScheduledTaskInfo -TaskName 'rigol-thd web'
```

### Where things are kept

| What | Where |
|---|---|
| Settings and recent addresses | `%APPDATA%\rigol-thd\settings.json` |
| Extra languages | `%APPDATA%\rigol-thd\locales\*.json` |
| Fonts for the PDF report | `C:\Windows\Fonts` and `%LOCALAPPDATA%\Microsoft\Windows\Fonts` |

`RIGOL_THD_STATE` moves the settings file somewhere else;
`RIGOL_THD_FONT` / `RIGOL_THD_FONT_BOLD` choose the PDF font. Segoe UI,
Calibri, Arial, Tahoma and Verdana are all found automatically, so the reports
come out with real text rather than the Courier fallback.

### What differs from Linux

- **The Restart button.** Windows has no `exec`, so the program starts a fresh
  copy of itself and the old one exits. The interface comes back on the same
  port, but the process ID changes — which is why the scheduled task is set to
  restart the program rather than to keep one process alive.
- **Printing reports to a file.** `rigol-thd.cmd --demo clean > report.txt`
  used to fail on the report's box-drawing characters, because a redirected
  stream falls back to the code page of the console (cp1252, cp857...). The
  output streams are now switched to UTF-8 on Windows, so no `chcp 65001` is
  needed.
- **The oscilloscope connection.** The raw socket (port 5555) needs nothing
  extra. For USB or a VISA address, install NI-VISA or `pip install pyvisa
  pyvisa-py`.
- **Scaled displays.** The desktop window asks Windows for the display scale
  and tells Tk about it, so at 125 % or 150 % the text is neither blurred nor
  too small.
- **A second instance.** Starting a second server on the same port fails with
  a clear error instead of quietly taking the port over, which is what
  `SO_REUSEADDR` would do on Windows.

---

## Command line

### Common examples

```bash
# 1 kHz, 500 cycles, 30 harmonics, 64× averaging
./rigol-thd --scope 192.168.1.50 --auto --f0 1000 --cycles 500 \
            --harmonics 30 --acq AVER --averages 64
```

```bash
# audio-band THD+N (20 Hz - 20 kHz), with the mains component out of the noise
./rigol-thd --scope 192.168.1.50 --auto --hp 20 --bw 20000 --exclude 45:55
```

```bash
# production test: exit code 2 when THD goes over 0.1 %
./rigol-thd --scope 192.168.1.50 --auto --limit 0.1 --quiet --format txt
```

```bash
# a PDF report, in Turkish
./rigol-thd --scope 192.168.1.50 --auto --lang tr --out report --format pdf
```

```bash
# continuous monitoring every 5 s, trend CSV + a report per measurement
./rigol-thd --scope 192.168.1.50 --auto --watch 5 --count 100 --out run/day1
```

```bash
# analyse a saved waveform
./rigol-thd --from-csv wave.csv --fs 2e6 --harmonics 40
./rigol-thd --from-npy wave.npy --fs 1e6
```

```bash
# from a script: one line of JSON
./rigol-thd --scope 192.168.1.50 --auto --json-stdout | jq .measurement.thd_f_pct
```

### The options at a glance

| Group | Options | What for |
|---|---|---|
| connection | `--scope`, `--sim`, `--demo`, `--list-demos`, `--timeout`, `--verbose`, `--retries`, `--max-fail` | address, simulation, bundled data, timeout, SCPI traffic, dropout recovery |
| instrument | `--ch`, `--auto`, `--cycles`, `--oversample`, `--acq`, `--averages`, `--coupling`, `--bwlimit`, `--probe`, `--vdiv`, `--no-autoscale`, `--max-mem`, `--mode`, `--fmt`, `--points` | channel and acquisition settings |
| analysis | `--f0`, `--harmonics`, `--window`, `--kaiser-beta`, `--hp`, `--bw`, `--exclude F1:F2`, `--no-sinefit`, `--sinefit-max`, `--limit` | analysis parameters |
| output | `--out`, `--format`, `--dark`, `--quiet`, `--json-stdout`, `--lang`, `--list-languages` | report files and language |
| continuous | `--watch`, `--count`, `--trend` | repeated measurement and the trend log (a dropout does not stop it) |
| level sweep | `--sweep-level START:STOP:STEPS`, `--gen-freq`, `--gen-source`, `--sweep-settle`, `--sweep-scale fixed\|follow` | step the built-in generator and tell where each harmonic comes from |
| frequency response | `--fresp START:STOP:POINTS`, `--fresp-level VRMS`, `--fresp-in CH`, `--fresp-atten X` (with `--ch`, `--gen-source`, `--sweep-settle`) | gain and phase against frequency, the -3 dB corners |
| appliance mode | `--web [PORT]`, `--bind`, `--connect`, `--profile`, `--state-file`, `--no-restart`, `--benchmark` | Pi/web interface, hardware profile, settings file, restart button, speed test |

`--format` takes: `txt, csv, json, pdf, png, html, wave, spectrum` (comma
separated; the default is `txt,csv,json,pdf,png,html`).

Windows: `rect, hann, hamming, blackman, blackmanharris (default), flattop,
kaiser`.

---

## Python API

```python
from rigol_thd import analyze, format_text, set_language, write_pdf
from rigol_thd.scope import MSO5000

with MSO5000("192.168.1.50", timeout=30.0) as sc:
    sc.auto_setup(1, f0=1000, cycles=200, max_harmonic=20, acq="HRESolution")
    fs, v, meta = sc.read_waveform(1)          # deep memory, WORD format

r = analyze(v, fs, max_harmonic=20, hp=20, bw=20000, meta=meta)

print(r.thd_f_pct, "%")        # THD referred to the fundamental
print(r.thdn_f_pct, "%")       # THD+N
print(r.sinad_db, r.enob)
for h in r.harmonics:
    print(h.order, h.freq, h.vrms, h.dbc, h.phase_deg)

print(format_text(r, meta))              # the full text report
write_pdf(r, "report.pdf", meta, v, limit=1.0)   # the PDF report

set_language("tr")                       # reports in another language
print(format_text(r, meta))
```

`analyze()` knows nothing about instruments — it works on an array of volts
from any source. A full frequency sweep is in
[`examples/api_example.py`](examples/api_example.py).

---

## Level sweep: where a harmonic comes from

A single measurement says *how much* distortion there is; it cannot say
*whose* it is. The MSO5000's own generator, its ADC and the crosstalk
between its channels all leave harmonics in the spectrum, and at -60 dBc
they look exactly like the device's. A level sweep tells them apart: the
generator is stepped from one level to another, the full automatic setup
and a measurement run at every step, and each harmonic's absolute level is
compared with the fundamental's on log-log axes.

| Slope | What the harmonic does | Where it comes from |
|---|---|---|
| ~ 0 | stays put while the signal grows; its dBc falls | the measurement: quantisation floor, crosstalk, the ADC |
| ~ 1 | grows with the signal; its dBc stays constant | it comes in with the signal: the generator or the source |
| > 1 | grows faster than the signal; its dBc rises | a non-linearity that worsens with level, or clipping ahead |
| in between | | more than one cause |

**The vertical scale is held** for the whole sweep: it is set once, with
the generator at the top level, and kept. That is what makes the slopes
mean something. With the scale following each level, whatever is referred
to the ADC's full scale (quantisation, the converter's own errors) grows
with the signal as well, reads as slope ~1 and passes for the generator's.
Held, quantisation stays put (slope ~0) and the converter's
non-linearity grows faster than the signal (slope >= 2); only what comes
in with the signal keeps slope ~1. The price is a smaller share of the ADC
at the low levels, which is the very effect being separated. *Vertical
scale: per level* (`--sweep-scale follow`) restores the old behaviour,
with a note under the verdicts. A V/div typed in the measurement settings
is used as the held scale.

The verdicts need enough to go on: quantisation spurs are erratic in a
short record, so use the profile's record length and five levels or more.

A harmonic that is lost in the noise at a level (less than 15 dB above the
noise of one FFT bin) is marked `*` and left out of the fit: the floor does
not change with level, so it would pull the slope towards zero and make a
real harmonic look like an artefact. Averaging (`AVER`) or a higher level
lifts it clear.

**In the web interface** the *Level sweep* card takes the generator (1 or
2), the frequency, the start and stop levels in volts rms, the number of
(logarithmic) steps, a settling time and the vertical scale (held by
default). Everything else (acquisition, averages, harmonics, band) comes
from the measurement settings. The sine fit is skipped: the verdicts come
from the FFT harmonics, and on a Pi 3 the fit is 9 of the ~13 s a level
takes.

On the MSO5104 used in development, with the generator wired straight to
CH1, the floor of the measurement itself is about -55 to -65 dBc per
harmonic (THD about 0.2 %) at 0.4-1 Vrms on 0.5 V/div: H3-H5 hold their
absolute level (150-600 uV) whatever the level. Averaging (AVER 64) lowers
the noise but not these spurs, and is three times slower; keep HRES.
Distortion below that is out of an 8-bit oscilloscope's reach (see *How
low you can go*).
The chart shows H2, H3 and THD+N in dBc against the measured fundamental;
below it are one sentence per harmonic, the table, and CSV/JSON downloads.
*Stop* ends the sweep after the current level.

**From the command line:**

```bash
rigol-thd --scope 192.168.1.50 --sweep-level 0.1:1:6 --gen-freq 1000 \
          --acq AVER --averages 64 --out run/sweep
```

writes `run/sweep_sweep.csv` and `run/sweep_sweep.json`. `--gen-source 2`
picks the second generator, `--sweep-settle` the wait after each change.

Connect the generator's output to the measured channel, either directly
(to measure the generator and the instrument) or through the device under
test. Afterwards the generator is put back as it was (function, frequency,
amplitude, offset, output on or off), also when the sweep stops early or
fails. Its range depends on the model: typically up to 5 Vpp (about
1.77 Vrms) into high impedance; the instrument refuses what it cannot do,
and the program reports the SCPI error instead of measuring something
else. Without the generator option the same error says so. The bundled
recordings (`demo`) cannot follow a generator; the simulation can:

```bash
rigol-thd --sim "sim:h3=-70,a2=2e-4,noise=2e-6" --sweep-level 0.1:1:5
```

(`hK=` is a harmonic in dBc that follows the level, `aK=` one of a fixed
amplitude in volts peak that does not.)

---

## Frequency response: gain against frequency

The built-in generator steps through a frequency range at a fixed level;
at each frequency the oscilloscope reads the device's output and, on a
second channel, its input, both from one capture. A sine of that
frequency is fitted to each channel: the ratio is the **gain** (dB), the
difference the **phase**. The result is a chart with the -3 dB corners
marked, a summary, a table, and CSV/JSON (and PNG) files.

```
generator ──┬──► amplifier ──► load ──► divider 1/N ──► CH1  (output)
            │
            └────────────────────────────────────────► CH2  (input)
```

- **The input channel** is recommended. The oscilloscope's own errors
  (its AC coupling at the low end, its bandwidth at the top) and the
  generator's level are the same on both channels and cancel; the phase is
  measured. Without one, the input is taken as the level the generator was
  set to, and the phase is not known.
- **The output divider** brings a power amplifier's output into the
  oscilloscope's range; its ratio (10 for 9k + 1k) is given as the
  *output attenuator* and multiplied back. Use 0.1 % resistors: their
  accuracy is the gain's.
- **A power amplifier needs a load** (8 Ω power resistor); measure each
  channel on its own. With a bridged (BTL) output neither speaker terminal
  is ground: the oscilloscope's ground clip on one would short the
  amplifier. Check with an ohmmeter between the black terminal and the
  input's ground before connecting.
- **Keep the level low** enough that the output does not clip anywhere in
  the range: a clipped point reads low, would pass for a roll-off, and is
  left out of the summary (marked `!`, drawn hollow).

Every frequency gets its own automatic setup: a time base of 20 cycles, a
sample rate for the first five harmonics, and each channel scaled on its
own. Acquisition mode, coupling and the probe come from the measurement
settings. The gain is referred to the point nearest 1 kHz; the -3 dB
corners are interpolated on the log frequency axis between the points
around them, so more points give closer corners. A point's THD comes as a
by-product (in the table), within the oscilloscope's floor (next section).

**In the web interface** the *Frequency response* card takes the
generator, the output and input channels, the level, the range, the
number of (logarithmic) points, the output attenuator and a settling time.
*Stop* ends the sweep after the current point; the generator is put back as
it was.

**From the command line:**

```bash
# output on CH1 through a 1/10 divider, input on CH2
rigol-thd --scope 192.168.1.50 --fresp 20:20000:31 --ch 1 --fresp-in 2 \
          --fresp-atten 10 --fresp-level 0.1 --out run/amp
```

writes `run/amp_fresp.csv`, `run/amp_fresp.json` and, with matplotlib,
`run/amp_fresp.png`. `--gen-source` and `--sweep-settle` apply as for the
level sweep. Without hardware, the simulation has an amplifier of gain
`amp`, -3 dB at `amp_fl` (first order) and `amp_fh` (second order) on CH1,
and the generator on CH2:

```bash
rigol-thd --sim "sim:amp=2,amp_fl=10,amp_fh=40000" --fresp 10:100000:31 \
          --fresp-in 2 --fresp-atten 10 --fresp-level 0.5
```

---

## How low you can go with an MSO5104

The MSO5104's ADC is **8 bit**. In an ideal 8-bit system SNR ≈ 6.02·8 + 1.76 ≈
**50 dB**, which puts the full-scale THD+N floor at roughly **0.3 %**. Getting
below that *requires* the following:

**1. Use HRES (high resolution) mode.** `--acq HRES` (the default).
High-resolution mode averages samples in hardware and lowers the noise. On
the MSO5104 used in development (firmware 00.01.03) the extra bits do not
reach the computer, though: WORD data carries 25 codes a division, the
same 8-bit steps as BYTE (seen in `y_increment` and `code_min`/`code_max`
in the JSON output).

**2. Averaging lowers the noise, not the ADC's spurs.** `--acq AVER
--averages 64` pushes random noise down by up to 18 dB, but the
quantisation spurs are locked to the signal and stay. Measured on the
MSO5104: harmonics no lower, three times slower than HRES.

**3. Fill the screen vertically.** `--auto` puts the signal at about 80 % of
the screen. Using half the screen costs 6 dB of dynamic range. If it clips,
the program warns you.

**4. Limit the bandwidth.** `--bwlimit 20M` (which `auto` picks by itself when
the fundamental and its harmonics are under 8 MHz) cuts wideband noise
substantially.

**5. Take a long enough record.** `--cycles 200` is the default; for
low-level harmonics 1000 cycles is better. The longer the record, the lower
the noise per bin while the harmonics stay put — that is spectral processing
gain.

**6. Sample rate.** `--oversample 6` aims for six times the highest harmonic.
Harmonics above Nyquist fold back into the wrong bin; the program detects
that, leaves them out of the THD and warns.

**7. Probe and coupling.** For low-level work use a direct coaxial connection
rather than a 10× probe, with `--coupling AC`. With a 1× probe pass
`--probe 1`.

**8. The purity of the source.** The THD you measure cannot be better than
your generator's own. Typical function generators sit between 0.1 % and 1 %.

**The practical limit**, measured on an MSO5104 with its own generator
wired to CH1 (a level sweep, 0.1 to 1 Vrms, scale held at 0.5 V/div): the
harmonics hold 100 to 600 uV whatever the level, i.e. about **-55 to
-65 dBc per harmonic and 0.2 % THD** at 0.4 to 1 Vrms. That is enough for
an amplifier's rated power (THD 1 %), the onset of clipping, a faulty
channel; the residual distortion of a good hi-fi amplifier (0.01 % and
below) needs a 24-bit audio analyser.

When these conditions are not met the program says so in the **WARNINGS**
section at the end of the report: clipping, too little of the screen in use,
NORM acquisition mode, a short record, harmonics above Nyquist, a THD close to
the noise floor.

---

## The two analysis methods

Every measurement is computed twice, independently, and both are reported.
Agreement between them is a good sign that the result is trustworthy.

**1. Windowed FFT.** The spectrum is taken with a Blackman–Harris window (the
default) and each harmonic's power is the sum of the bins in its main lobe.
This is robust against the spectral leakage you get when the record does not
hold a whole number of cycles. The normalisation is Parseval-consistent: the
sum over the sine set gives V²_rms directly, with no separate ENBW correction.
The fundamental frequency is found to sub-bin resolution as the
power-weighted centre of the main lobe.

**2. Harmonic sine fitting in the time domain.** A model of DC + N harmonics
is fitted by least squares, with f0 refined by a golden-section search.
Windows and leakage never enter into it; on short records and for very low
harmonics it is more accurate than the FFT. The RMS of the residual is a
direct measure of the noise.

The self-test output (known signals, including a non-integer cycle count):

```
OK    single h3, -60 dBc     expected  0.10000 %   FFT  0.10000 % (deviation  0.00 %)
OK    mixed h2/h3/h5         expected  0.22541 %   FFT  0.22541 % (deviation  0.00 %)
OK    large distortion       expected 11.18565 %   FFT 11.18565 % (deviation  0.00 %)
OK    f0 off the bin grid    expected  0.17783 %   FFT  0.17783 % (deviation  0.00 %)
OK    8 bit + noise          expected  0.59261 %   FFT  0.58826 % (deviation  0.73 %)
OK    f0 accuracy            expected 1234.567000 Hz  measured 1234.567000 Hz
```

---

## What the metrics mean

With V<sub>k</sub> the RMS amplitude of the k-th harmonic:

| Metric | Definition | Note |
|---|---|---|
| **THD (F)** | √(ΣV²<sub>k≥2</sub>) / V₁ | Referred to the fundamental — the IEEE/audio convention. The default in the reports. |
| **THD (R)** | √(ΣV²<sub>k≥2</sub>) / √(ΣV²<sub>k≥1</sub>) | Referred to the total RMS — common in the IEC/power world. At low distortion the two are equal. |
| **THD+N** | √(in-band total − fundamental − DC) / V₁ | Harmonics **and** noise **and** spurs. |
| **SINAD** | 20·log₁₀(V₁ / THD+N voltage) | THD+N expressed in dB. |
| **SNR** | 20·log₁₀(V₁ / noise) | Harmonics and spurs excluded. The noise floor is a robust median-based estimate, so a lone spur does not inflate it. |
| **ENOB** | (SINAD − 1.76) / 6.02 | The effective number of bits of the whole measurement chain. |
| **SFDR** | The gap between the fundamental and the largest other peak | Harmonics count as candidates. |

**Phase convention:** harmonic phases are given as `φ_k − k·φ₁`, i.e. relative
to the fundamental's phase, in (−180°, +180°]. That quantity does not depend
on f0 sitting exactly at a bin centre.

**Band limits:** `--hp` / `--bw` only affect THD+N, SINAD, SNR and the noise
figure, and harmonics that fall outside the band are left out of the THD
(marked "excluded" in the table).

**Note — the two SNR figures:** the FFT's SNR is median-based and therefore
*excludes* discrete spurs; the sine fit's SNR counts the whole residual (noise
and spurs together). Since quantisation noise is not white and produces
discrete spurs, a few dB between the two is normal on an 8-bit oscilloscope —
and it tells you something.

---

## Output files

With `--out run/run1 --format txt,csv,json,pdf,png,html,wave,spectrum`:

| File | Contents |
|---|---|
| `run1.txt` | the full text report, as printed |
| `run1.csv` | the summary + the harmonic table + the spurs + the warnings |
| `run1.json` | every result, machine readable (for scripts) |
| `run1.pdf` | the printable report: headline figures, vector charts, harmonic table (no extra packages) |
| `run1.png` | spectrum + waveform + harmonic bars (dark theme with `--dark`) |
| `run1.html` | a shareable single-file report with the charts embedded |
| `run1_wave.csv` | the raw waveform (time, volt) |
| `run1_spectrum.csv` | the spectrum (freq, Vrms, dBc) |
| `run1_trend.csv` | one line per measurement under `--watch` |

---

## Troubleshooting

**`could not connect` / timeouts**
Check that LAN is enabled on the instrument and that the IP is right
(Utility → IO Setting → LAN Conf). If `ping` works, try port 5555:
`nc -vz 192.168.1.50 5555`. Only one client can be connected at a time — close
Rigol's own software or any other session.

**`read timed out`**
A deep-memory read takes a while. Pass `--timeout 60`, or choose a smaller
memory depth with `--max-mem 1e6`.

**`the fundamental could not be measured`**
The oscilloscope cannot find a trigger. Check that the signal is on screen,
give the frequency by hand with `--f0 1000`, or press AUTO on the instrument
first.

**THD much higher than expected**
Read the WARNINGS section of the report. The usual causes: NORM acquisition
mode (use `--acq HRES`), too little of the screen in use, clipping, 10× probe
noise, the generator's own distortion.

**THD disappears into the noise**
Add `--acq AVER --averages 64`, `--cycles 1000`, `--bwlimit 20M`.

**The harmonic table says "aliased"**
That harmonic is above Nyquist and has folded back; it was not counted in the
THD. Raise `--oversample` or lower `--harmonics`.

**The PDF has square boxes instead of accented letters**
No TrueType font was found and the base-14 fallback was used. Install one
(`sudo apt install fonts-dejavu-core`) or point `RIGOL_THD_FONT` at a `.ttf`.

**Windows: `'py' is not recognized` or `No module named numpy`**
Python is not on the PATH, or numpy is missing from the interpreter that was
found. `py -3 -m pip install numpy` installs it;
`py -3 -c "import numpy, sys; print(sys.executable, numpy.__version__)"` shows
which interpreter the launcher is using.

**Windows: the browser says the page cannot be reached**
`rigol-thd-web.cmd` starts the server in a window of its own — look at what it
printed there. A port already in use is reported as "address already in use";
pick another one with `rigol-thd-web.cmd 9000`.

**Windows: nothing can reach the interface from another computer**
Start it with `--bind 0.0.0.0` (`rigol-thd.cmd --web 8080 --bind 0.0.0.0`) and
allow the connection when Windows Firewall asks. Remember that the interface
has no password.

---

## SCPI commands used

For reference, or to adapt for a script of your own:

```
*IDN?                              instrument identity
:RUN / :STOP / :SINGle             acquisition control
:TRIGger:STATus?                   trigger state
:CHANnel<n>:DISPlay|COUPling|BWLimit|SCALe|OFFSet|PROBe|IMPedance|UNITs
:ACQuire:TYPE  NORMal|AVERages|PEAK|HRESolution
:ACQuire:AVERages <n>
:ACQuire:MDEPth  AUTO|1000|10000|...|200000000
:ACQuire:SRATe?                    the real sample rate
:TIMebase:MAIN:SCALe|OFFSet
:MEASure:ITEM? FREQuency|VPP|VTOP|VBASe|VMAX|VMIN,CHANnel<n>
:WAVeform:SOURce CHANnel<n>
:WAVeform:MODE   NORMal|RAW
:WAVeform:FORMat WORD|BYTE
:WAVeform:PREamble?                format,type,points,count,xinc,xorig,xref,yinc,yorig,yref
:WAVeform:STARt / :WAVeform:STOP   block boundaries (required in RAW mode)
:WAVeform:DATA?                    IEEE 488.2 definite-length block

level sweep and frequency response (the built-in generator):
:SOURce<n>:FUNCtion SINusoid       a sine
:SOURce<n>:FREQuency <Hz>
:SOURce<n>:VOLTage <Vpp>          amplitude, peak to peak
:SOURce<n>:VOLTage:OFFSet <V>
:SOURce<n>:OUTPut ON|OFF
:SYSTem:ERRor?                     checked after the generator commands
```

The voltage conversion is `V = (raw_code − yorigin − yreference) × yincrement`,
and the sample interval is `xincrement`.

In RAW mode the data is read in blocks (125,000 points for WORD, 250,000 for
BYTE) and the instrument is stopped with `:STOP` before the read.

---

## Project layout

```
rigol_thd/
  analysis.py    FFT and sine fitting; every metric (numpy)
  scope.py       the MSO5000 SCPI driver; raw socket and pyvisa transports
  demo.py        the bundled recordings and DemoScope
  simulate.py    a parametric signal generator (SimScope)
  sweep.py       the level sweep: steps, the loop, slope verdicts, CSV
  freqresp.py    the frequency response: steps, tone fit, gain, corners
  waveio.py      reading waveforms from CSV / NPY files
  webapp.py      stdlib HTTP server, measurement worker, JSON API
  webpage.py     the single-file web interface (canvas charts, no CDN)
  gui.py         the Tkinter desktop window (needs matplotlib)
  plotting.py    PNG charts (needs matplotlib)
  pdfwriter.py   a minimal PDF writer: xref, Flate streams, embedded fonts
  pdfreport.py   the PDF report layout and its vector charts
  report.py      txt / csv / json / html output and the trend log
  settings.py    persistent settings (written atomically)
  i18n.py        the translation layer and locale-file discovery
  tuning.py      hardware profiles and the speed test
  platformsupport.py  the Linux / Windows / macOS differences, in one place
  cli.py         the command line
  data/          the demo recordings (*.npz, raw ADC codes)
  locales/       the translations (en.json, tr.json)

tests/
  run_all.py          runs every suite below in turn
  mock_mso5000.py     a fake MSO5000 SCPI server that can inject faults
  test_faults.py      behaviour when a transfer breaks
  test_demo.py        the bundled data sets
  test_i18n.py        locale files, fallback, user overrides
  test_pdf.py         the PDF writer and the report
  test_sweep.py       the level sweep: verdicts, SCPI, web, command line
  test_fresp.py       the frequency response: accuracy, SCPI, web, CLI
  test_web_params.py  every command-line option has a control in the interface
  test_web_apply.py   values sent from the interface really take effect
  test_restart.py     restarting from the interface
  test_platform.py    the per-operating-system behaviour (both branches)

tools/
  make_demo_data.py   regenerates the demo recordings (fixed seeds)

deploy/
  install_pi.sh       Raspberry Pi installation
  rigol-thd.service   the systemd unit
  rigol-thd.default   service settings
  windows/
    install_task.ps1  registers the scheduled task on Windows

rigol-thd             launcher for Linux and macOS
rigol-thd.cmd         launcher for Windows
rigol-thd-web.cmd     Windows: starts the web interface and a browser

examples/             example reports and API usage
```

Everything in `examples/` comes from the bundled `amp` data set, so it can be
reproduced:

```bash
./rigol-thd --demo amp --harmonics 20 --limit 1.0 \
            --out examples/example_report --format txt,pdf,png,html
./rigol-thd --demo amp --harmonics 20 --limit 1.0 --lang tr \
            --out examples/example_report_tr --format pdf
```

---

## Development and testing

No hardware is needed; every suite runs without an oscilloscope.

```bash
python3 tests/run_all.py           # all of the below, with a summary

python3 -m rigol_thd --selftest    # analysis accuracy + the demo data sets
python3 tests/test_demo.py         # the data sets in detail
python3 tests/test_faults.py       # dropouts and interruptions
python3 tests/test_i18n.py         # locale files, fallback, user overrides
python3 tests/test_pdf.py          # the PDF writer and the report
python3 tests/test_sweep.py        # the level sweep, end to end
python3 tests/test_fresp.py        # the frequency response, end to end
python3 tests/test_web_params.py   # command line <-> web interface
python3 tests/test_web_apply.py    # every web parameter really takes effect
python3 tests/test_platform.py     # the Windows and Unix branches, side by side
python3 tests/test_restart.py      # restarting from the interface (own process)
```

To regenerate the demo recordings:

```bash
python3 tools/make_demo_data.py
```

The seeds are fixed, so the output is identical bit for bit. The expected THD
values are computed with a **direct Fourier integral** over one cycle of the
ideal wave, so the tests check the analysis against an independent reference
rather than against its own generator.

`tests/test_web_params.py` also checks the translations: every `{{marker}}` in
the page template has to resolve, and every shipped locale has to define every
key English does. A new user-visible string that nobody translated fails the
test.

The core modules use only `numpy` and the standard library — `matplotlib`,
`pyvisa` and `tkinter` are optional and are imported only on the paths that
need them. The PDF report needs nothing at all beyond the standard library.

---

## License

MIT, Copyright (c) 2026 Emre Kocaşallı — see [LICENSE](LICENSE) for the details.

Change history: [CHANGELOG.md](CHANGELOG.md).
