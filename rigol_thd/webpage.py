"""The single-file HTML/CSS/JS page served by the web interface.

Nothing is loaded from the internet (a lab network is often air-gapped) and
the charts are drawn in the browser on a ``<canvas>``, so the Raspberry Pi
never has to run matplotlib.

The page is a template: ``{{web.connect}}``-style markers are replaced
with the translated text when the page is served, and the strings the
JavaScript needs at run time are injected as a ``T`` object.  :func:`render`
does both, so switching language only means serving the page again.
"""
from __future__ import annotations

import html as _html
import json
import re

#: Locale key prefixes whose strings are handed to the browser.
JS_PREFIXES = ("web.", "col.", "note.", "verdict.", "report.", "plot.")

_MARKER = re.compile(r"\{\{([a-zA-Z0-9_.]+)\}\}")


def page_strings() -> dict:
    """The strings the page's JavaScript looks up at run time."""
    from .i18n import strings
    all_strings = strings()
    return {k: v for k, v in all_strings.items()
            if k.startswith(JS_PREFIXES)}


def render(*, languages: list[dict] | None = None) -> str:
    """Return the page in the language that is currently selected."""
    from .i18n import current, current_meta, t
    from .i18n import available as available_languages
    from . import __version__

    langs = languages if languages is not None else available_languages()
    meta = current_meta()
    head = ("<script>window.LANG=" + json.dumps(current())
            + ";window.LOCALE=" + json.dumps(meta.get("number_locale") or "en")
            + ";window.LANGS=" + json.dumps(langs, ensure_ascii=False)
            + ";window.T=" + json.dumps(page_strings(), ensure_ascii=False)
            + ";</script>")
    out = _MARKER.sub(lambda m: _html.escape(t(m.group(1)), quote=True), PAGE)
    return (out.replace("<!--I18N-->", head)
               .replace("<!--VERSION-->", _html.escape(__version__))
               .replace('<html lang="en"', f'<html lang="{current()}"'))



PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{web.app_title}}</title>
<!--I18N-->
<style>
/* ---- design tokens --------------------------------------------------- */
:root{color-scheme:light;
 --bg:#f5f6f8; --surface:#ffffff; --surface-2:#f3f5f7; --raise:#ffffff;
 --line:#e2e6ea; --line-soft:#edf0f3;
 --fg:#13171c; --mut:#687481; --faint:#8b949e;
 --accent:#1f6feb; --accent-ink:#ffffff; --accent-soft:rgba(31,111,235,.10);
 --s1:#1f6feb; --s2:#e8730c; --s3:#0ea47a;
 --ok:#0f7b45; --okbg:rgba(15,123,69,.10);
 --bad:#c3281c; --badbg:rgba(195,40,28,.09);
 --warn:#8a5a00; --warnbg:#fff4de; --warnline:#f0c374;
 --grid:#eceef1;
 --shadow:0 1px 2px rgba(16,24,40,.05),0 8px 20px -12px rgba(16,24,40,.18);
 --shadow-sm:0 1px 2px rgba(16,24,40,.06);
 --r:14px; --r-sm:9px;
 --mono:ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,monospace;}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]){
 color-scheme:dark;
 --bg:#0e1116; --surface:#161b22; --surface-2:#1b222b; --raise:#1d242e;
 --line:#262d37; --line-soft:#1f262f;
 --fg:#e6eaf0; --mut:#9aa5b1; --faint:#78828e;
 --accent:#4d8dff; --accent-ink:#06101f; --accent-soft:rgba(77,141,255,.16);
 --s1:#4d8dff; --s2:#f0883e; --s3:#2dd4a7;
 --ok:#4ade80; --okbg:rgba(74,222,128,.12);
 --bad:#ff7b72; --badbg:rgba(255,123,114,.12);
 --warn:#f0b429; --warnbg:#2a2317; --warnline:#6b541a;
 --grid:#222a34;
 --shadow:0 1px 2px rgba(0,0,0,.4),0 10px 28px -14px rgba(0,0,0,.7);
 --shadow-sm:0 1px 2px rgba(0,0,0,.35);}}
:root[data-theme=dark]{color-scheme:dark;
 --bg:#0e1116; --surface:#161b22; --surface-2:#1b222b; --raise:#1d242e;
 --line:#262d37; --line-soft:#1f262f;
 --fg:#e6eaf0; --mut:#9aa5b1; --faint:#78828e;
 --accent:#4d8dff; --accent-ink:#06101f; --accent-soft:rgba(77,141,255,.16);
 --s1:#4d8dff; --s2:#f0883e; --s3:#2dd4a7;
 --ok:#4ade80; --okbg:rgba(74,222,128,.12);
 --bad:#ff7b72; --badbg:rgba(255,123,114,.12);
 --warn:#f0b429; --warnbg:#2a2317; --warnline:#6b541a;
 --grid:#222a34;
 --shadow:0 1px 2px rgba(0,0,0,.4),0 10px 28px -14px rgba(0,0,0,.7);
 --shadow-sm:0 1px 2px rgba(0,0,0,.35);}

*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--fg);
 font:15px/1.55 ui-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,
 'Helvetica Neue',Arial,sans-serif;
 -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
main{max-width:1240px;margin:0 auto;padding:18px 16px 56px}
.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.small{font-size:.8rem;color:var(--mut)}
.grow{flex:1 1 auto;min-width:0}
.row{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
.nowrap{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

/* ---- top bar ---------------------------------------------------------- */
.topbar{position:sticky;top:0;z-index:40;background:var(--surface);
 border-bottom:1px solid var(--line);box-shadow:var(--shadow-sm)}
@supports(backdrop-filter:blur(8px)){.topbar{backdrop-filter:saturate(1.6) blur(10px);
 background:color-mix(in srgb,var(--surface) 86%,transparent)}}
.topin{max-width:1240px;margin:0 auto;padding:10px 16px;
 display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:9px;font-weight:680;
 font-size:1.02rem;letter-spacing:-.01em;margin-right:4px}
.brand .ver{font-size:.72rem;font-weight:500;color:var(--mut);
 letter-spacing:0;margin-left:2px}
.dot{width:9px;height:9px;border-radius:50%;background:var(--faint);
 box-shadow:0 0 0 3px transparent;transition:background .2s,box-shadow .2s}
.dot.on{background:var(--ok);box-shadow:0 0 0 3px var(--okbg)}
.dot.err{background:var(--bad);box-shadow:0 0 0 3px var(--badbg)}
.dot.warn{background:var(--warn);box-shadow:0 0 0 3px var(--warnbg)}
.sep{width:1px;height:22px;background:var(--line);margin:0 2px}
.topright{display:flex;gap:9px;align-items:center;margin-left:auto}
@media(max-width:560px){.topright{margin-left:0}.sep{display:none}}

/* ---- controls --------------------------------------------------------- */
input,select,button,textarea{font:inherit;color:var(--fg)}
input,select{background:var(--surface);border:1px solid var(--line);
 border-radius:var(--r-sm);padding:7px 10px;min-height:36px;
 transition:border-color .15s,box-shadow .15s}
input[type=checkbox]{min-height:0;accent-color:var(--accent);
 width:16px;height:16px;margin:0}
input[type=file]{padding:5px 8px;background:var(--surface-2)}
input::placeholder{color:var(--faint)}
input:hover:not(:disabled),select:hover:not(:disabled){border-color:var(--mut)}
input:focus-visible,select:focus-visible,button:focus-visible,
a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);
 outline-offset:2px}
input:focus,select:focus{border-color:var(--accent);
 box-shadow:0 0 0 3px var(--accent-soft);outline:none}
.btn{cursor:pointer;background:var(--surface);border:1px solid var(--line);
 border-radius:var(--r-sm);padding:7px 13px;min-height:36px;font-weight:530;
 display:inline-flex;align-items:center;gap:6px;white-space:nowrap;
 transition:background .15s,border-color .15s,transform .06s,box-shadow .15s}
.btn:hover:not(:disabled){background:var(--surface-2);border-color:var(--mut)}
.btn:active:not(:disabled){transform:translateY(1px)}
.btn:disabled{opacity:.42;cursor:not-allowed}
.btn.primary{background:var(--accent);border-color:var(--accent);
 color:var(--accent-ink);font-weight:620;
 box-shadow:0 1px 2px rgba(16,24,40,.12)}
.btn.primary:hover:not(:disabled){filter:brightness(1.07);
 background:var(--accent);border-color:var(--accent)}
.btn.icon{padding:7px 9px;min-width:38px;justify-content:center;
 color:var(--mut)}
.btn.icon:hover:not(:disabled){color:var(--fg)}
.btn.icon svg{width:17px;height:17px;display:block}
.btn.warnish{border-color:var(--warnline);color:var(--warn)}
.check{display:inline-flex;align-items:center;gap:7px;font-size:.82rem;
 color:var(--mut);cursor:pointer;user-select:none}
select.compact{padding:7px 8px;max-width:160px}

/* ---- banners ---------------------------------------------------------- */
.banner{display:block;margin:0 0 12px;padding:10px 13px;border-radius:var(--r-sm);
 font-size:.85rem;line-height:1.5;border:1px solid var(--line);
 background:var(--surface);box-shadow:var(--shadow-sm)}
.banner b{font-weight:650}
.banner.alert{background:var(--warnbg);border-color:var(--warnline);
 color:var(--fg)}
.banner.alert b{color:var(--warn)}
.banner.info{border-left:3px solid var(--accent)}
.banner.demo{border-left:3px solid var(--s3)}
.statusline{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;
 margin:0 0 14px;font-size:.78rem;color:var(--mut)}
.statusline .idn{font-family:var(--mono);color:var(--fg);opacity:.75}

/* ---- panels and cards -------------------------------------------------- */
.panel,.card{background:var(--surface);border:1px solid var(--line);
 border-radius:var(--r);box-shadow:var(--shadow);margin:0 0 16px}
.panel-head,.card-head{display:flex;align-items:baseline;gap:10px;
 flex-wrap:wrap;padding:13px 16px 0}
.panel-head{align-items:center;padding-top:11px}
.panel-head .btn,.panel-head .check{align-self:center}
.panel-head h2,.card-head h2{font-size:.82rem;font-weight:660;margin:0;
 letter-spacing:.06em;text-transform:uppercase;color:var(--mut)}
.card-head .sub{font-size:.78rem;color:var(--mut)}
.panel-body,.card-body{padding:12px 16px 16px}
.card.chart .card-body{padding:6px 12px 12px}

/* ---- form grid --------------------------------------------------------- */
.ctl{display:grid;grid-template-columns:repeat(auto-fit,minmax(142px,1fr));
 gap:11px}
.ctl label{display:flex;flex-direction:column;gap:5px;font-size:.73rem;
 color:var(--mut);font-weight:550;letter-spacing:.015em}
.ctl input,.ctl select{width:100%}
.ctl label.wide{grid-column:span 2;min-width:0}
@media(max-width:560px){.ctl label.wide{grid-column:span 1}}

details#advbox{margin-top:14px;border-top:1px solid var(--line-soft);
 padding-top:12px}
details#advbox summary{cursor:pointer;color:var(--accent);user-select:none;
 font-size:.82rem;font-weight:560;padding:3px 0;list-style:none;
 display:flex;align-items:center;gap:7px}
details#advbox summary::-webkit-details-marker{display:none}
details#advbox summary::before{content:'';width:0;height:0;
 border:4.5px solid transparent;border-left-color:currentColor;
 transition:transform .18s;transform-origin:25% 50%}
details#advbox[open] summary::before{transform:rotate(90deg)}
details#advbox[open] summary{margin-bottom:10px}
.advgrp{font-size:.7rem;letter-spacing:.08em;text-transform:uppercase;
 color:var(--faint);margin:16px 1px 8px;font-weight:650;
 display:flex;align-items:center;gap:9px}
.advgrp::after{content:'';flex:1;height:1px;background:var(--line-soft)}

/* ---- action bar -------------------------------------------------------- */
.actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap;
 margin-top:16px;padding-top:14px;border-top:1px solid var(--line-soft)}
.actions .stat{font-size:.8rem;color:var(--mut);font-variant-numeric:tabular-nums}
progress{width:150px;height:6px;border:none;border-radius:99px;
 background:var(--surface-2);overflow:hidden;appearance:none}
progress::-webkit-progress-bar{background:var(--surface-2);border-radius:99px}
progress::-webkit-progress-value{background:var(--accent);border-radius:99px}
progress::-moz-progress-bar{background:var(--accent);border-radius:99px}

/* ---- verdict ----------------------------------------------------------- */
.verdict{display:flex;align-items:center;gap:10px;padding:12px 16px;
 border-radius:var(--r);border:1px solid var(--line);margin:0 0 16px;
 font-size:.92rem;box-shadow:var(--shadow-sm)}
.verdict.ok{background:var(--okbg);border-color:transparent}
.verdict.no{background:var(--badbg);border-color:transparent}
.verdict .tag{font-weight:700;letter-spacing:.04em;padding:2px 9px;
 border-radius:99px;font-size:.78rem;text-transform:uppercase}
.verdict.ok .tag{background:var(--ok);color:var(--surface)}
.verdict.no .tag{background:var(--bad);color:var(--surface)}
.pass{color:var(--ok);font-weight:650} .fail{color:var(--bad);font-weight:650}

/* ---- KPIs -------------------------------------------------------------- */
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(152px,1fr));
 gap:11px;margin:0 0 16px}
.kpi{background:var(--surface);border:1px solid var(--line);
 border-radius:var(--r);padding:11px 13px;box-shadow:var(--shadow-sm);
 position:relative;overflow:hidden;transition:box-shadow .18s,transform .18s}
.kpi:hover{box-shadow:var(--shadow);transform:translateY(-1px)}
.kpi.lead::before{content:'';position:absolute;inset:0 0 auto 0;height:2px;
 background:var(--accent)}
.kpi .k{font-size:.68rem;color:var(--mut);text-transform:uppercase;
 letter-spacing:.07em;font-weight:620}
.kpi .v{font-size:1.32rem;font-weight:660;font-variant-numeric:tabular-nums;
 line-height:1.3;letter-spacing:-.015em;margin-top:2px}
.kpi.lead .v{color:var(--accent)}
.kpi .s{font-size:.73rem;color:var(--mut);font-variant-numeric:tabular-nums;
 min-height:1.05em}

/* ---- charts ------------------------------------------------------------ */
.legend{display:flex;gap:15px;flex-wrap:wrap;font-size:.75rem;color:var(--mut);
 margin-left:auto}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:10px;height:10px}
.sw1{background:var(--s1);border-radius:2px}
.sw2{background:var(--s2);clip-path:polygon(50% 100%,0 0,100% 0)}
.sw3{background:var(--s3);border-radius:50%}
.swn{width:14px;height:0;border-top:2px dashed var(--mut)}
.cv{position:relative}
/* progress dialog: every wait the user has to sit through */
.modal{position:fixed;inset:0;z-index:50;display:flex;align-items:center;
 justify-content:center;padding:16px;
 background:color-mix(in srgb,var(--bg) 55%,transparent);
 backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px)}
.modal[hidden]{display:none}
.mbox{background:var(--surface);border:1px solid var(--line);
 border-radius:var(--r);box-shadow:var(--shadow);width:min(460px,100%);
 padding:20px 22px 18px}
.mbox h3{margin:0;font-size:1rem;font-weight:660;letter-spacing:-.01em}
.mstat{margin-top:6px;font-size:.86rem;color:var(--mut);min-height:1.3em;
 overflow-wrap:anywhere}
.mbar{position:relative;height:8px;border-radius:99px;overflow:hidden;
 margin:16px 0 12px;background:color-mix(in srgb,var(--accent) 14%,transparent)}
.mbar>div{position:absolute;inset:0 auto 0 0;width:0;border-radius:99px;
 background:var(--accent);transition:width .35s ease}
.mbar.ind>div{width:32%;animation:mbind 1.25s ease-in-out infinite}
@keyframes mbind{0%{left:-32%}100%{left:100%}}
@media(prefers-reduced-motion:reduce){
 .mbar.ind>div{animation:none;left:0;width:100%;opacity:.45}}
.mfoot{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.mfoot .small{font-variant-numeric:tabular-nums}
.mk{border-radius:50%}
.mk.k1{background:var(--s1)}.mk.k2{background:var(--s2)}.mk.k3{background:var(--s3)}
.swverd{margin:12px 0;padding:0;list-style:none;font-size:.84rem}
.swverd li{padding:6px 10px;border-left:3px solid var(--line);margin:4px 0}
.swverd li.fixed{border-left-color:var(--warnline)}
.swverd li.tracks{border-left-color:var(--s3)}
.swverd li.grows,.swverd li.mixed{border-left-color:var(--s2)}
td.nm{color:var(--faint)}
#swtbl th:last-child,#swtbl td:last-child{text-align:right}
#swtbl th .u{text-transform:none}
#swtbl tr.clip td{color:var(--bad)}
canvas{display:block;width:100%;touch-action:none}
#frtbl th:not(:first-child),#frtbl td:not(:first-child){text-align:right}
#frtbl tr.clip td{color:var(--bad)}
#csp{height:330px} #cwv{height:210px} #csw{height:300px} #cfr{height:320px}
@media(max-width:620px){#csp{height:250px} #cwv{height:165px} #csw{height:230px}
 #cfr{height:240px}}
#tip{position:absolute;pointer-events:none;display:none;
 background:var(--raise);border:1px solid var(--line);border-radius:var(--r-sm);
 padding:7px 10px;font-size:.76rem;line-height:1.45;box-shadow:var(--shadow);
 white-space:nowrap;z-index:5;font-variant-numeric:tabular-nums}
#tip b{font-size:.82rem}

/* ---- table ------------------------------------------------------------- */
.tablewrap{overflow-x:auto;margin:0 -16px;padding:0 16px}
table{border-collapse:collapse;width:100%;font-size:.84rem}
th,td{padding:7px 10px;border-bottom:1px solid var(--line-soft);
 text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
th:first-child,td:first-child,th:last-child,td:last-child{text-align:left}
thead th{color:var(--mut);font-weight:620;font-size:.69rem;
 text-transform:uppercase;letter-spacing:.06em;
 border-bottom:1px solid var(--line);position:sticky;top:0;
 background:var(--surface)}
tbody tr:hover{background:var(--surface-2)}
tbody tr:last-child td{border-bottom:none}
tr.ex td{color:var(--faint)}
td:last-child{color:var(--mut);font-size:.78rem}

/* ---- warnings and downloads -------------------------------------------- */
.wrow{border-left:3px solid var(--warn);background:var(--surface-2);
 padding:8px 12px;border-radius:0 var(--r-sm) var(--r-sm) 0;margin:7px 0;
 font-size:.84rem}
.dl{display:flex;gap:9px;flex-wrap:wrap}
.dl a{font-size:.82rem;color:var(--fg);text-decoration:none;font-weight:530;
 border:1px solid var(--line);border-radius:99px;padding:6px 14px;
 background:var(--surface);transition:border-color .15s,color .15s,
 background .15s}
.dl a:hover{border-color:var(--accent);color:var(--accent);
 background:var(--accent-soft)}
.dl a:first-child{border-color:var(--accent);color:var(--accent)}
.foot{margin-top:10px;font-size:.76rem;color:var(--faint)}

@keyframes fade{from{opacity:0;transform:translateY(4px)}to{opacity:1}}
.fade{animation:fade .22s ease-out}
@media(prefers-reduced-motion:reduce){*{animation:none!important;
 transition:none!important}}
@media(max-width:640px){
 /* three wrapped rows of controls would eat half a phone screen */
 .topbar{position:static}
 main{padding:14px 12px 44px}
 .topin{padding:9px 12px;gap:8px}
 .kpi .v{font-size:1.16rem}
 .panel-head,.card-head{padding:12px 13px 0}
 .panel-body,.card-body{padding:11px 13px 14px}
 .tablewrap{margin:0 -13px;padding:0 13px}
 #res{min-width:0;flex:1 1 150px}
 .brand span.t{display:none}}
</style></head><body>

<header class="topbar"><div class="topin">
  <h1 class="brand"><span class="dot" id="dot"></span>
    <span class="t">{{web.app_title}}
      <span class="ver mono" id="ver">v<!--VERSION--></span></span></h1>
  <input id="res" class="mono" style="min-width:218px" list="recent"
         placeholder="192.168.1.50" title="{{web.resource_tip}}"
         aria-label="{{web.resource_tip}}">
  <datalist id="recent"></datalist>
  <button id="bconn" class="btn">{{web.connect}}</button>
  <button id="bsim" class="btn" title="{{web.sim_tip}}">{{web.sim}}</button>
  <select id="demo" class="btn" title="{{web.demo_tip}}"
          style="display:none;max-width:206px"></select>
  <button id="brelink" class="btn warnish" title="{{web.relink_tip}}"
          style="display:none">{{web.relink}}</button>
  <div class="topright">
    <span class="sep"></span>
    <select id="lang" class="btn compact" title="{{web.language_tip}}"></select>
    <button id="brestart" class="btn" title="{{web.restart_tip}}"
            style="display:none">{{web.restart}}</button>
    <button id="btheme" class="btn icon" title="{{web.theme}}"
            aria-label="{{web.theme}}"></button>
  </div>
</div></header>

<main>
<div class="statusline">
  <span class="idn nowrap" id="idn">{{web.no_link}}</span>
  <span class="grow"></span>
  <span id="cfgnote"></span>
</div>
<div id="linkwarn" class="banner alert" style="display:none"></div>
<div id="demonote" class="banner demo" style="display:none"></div>

<section class="panel">
<div class="panel-head"><h2>{{web.measure_settings}}</h2>
  <span class="grow"></span>
  <label class="check" title="{{web.autoconnect_tip}}">
    <input type="checkbox" id="auto"> {{web.autoconnect}}</label>
  <button id="bsave" class="btn" title="{{web.save_tip}}">{{web.save}}</button>
</div>
<div class="panel-body">
<div class="ctl">
  <label>{{web.channel}}<select id="ch"><option>1</option><option>2</option>
    <option>3</option><option>4</option></select></label>
  <label>{{web.acquisition}}<select id="acq">
    <option value="HRESolution">{{web.acq_hres}}</option>
    <option value="AVERages">AVERages</option>
    <option value="NORMal">NORMal</option></select></label>
  <label>{{web.averages}}<input id="avg" type="number" value="16" min="2"
    max="65536"></label>
  <label>{{web.coupling}}<select id="coup"><option>AC</option><option>DC</option>
    </select></label>
  <label>{{web.bwlimit}}<select id="bwl"><option>auto</option><option>OFF</option>
    <option>20M</option><option>250M</option></select></label>
  <label>{{web.f0_auto}}<input id="f0" class="mono"
    placeholder="{{web.auto}}"></label>
  <label>{{web.cycles}}<input id="cycles" type="number" value="200" min="10">
    </label>
  <label>{{web.harmonics}}<input id="harm" type="number" value="20" min="2"
    max="100"></label>
  <label>{{web.window}}<select id="win"></select></label>
  <label>{{web.band_low}}<input id="hp" class="mono" placeholder="-"></label>
  <label>{{web.band_high}}<input id="bw" class="mono" placeholder="-"></label>
  <label>{{web.thd_limit}}<input id="lim" class="mono" placeholder="-"></label>
</div>

<details id="advbox">
<summary>{{web.advanced}}</summary>

<div class="advgrp">{{web.grp_scope}}</div>
<div class="ctl">
  <label title="{{web.setup_tip}}">
    {{web.setup}}<select id="auto_setup">
    <option value="1">{{web.setup_auto}}</option>
    <option value="0">{{web.setup_none}}</option></select></label>
  <label title="{{web.oversample_tip}}">
    {{web.oversample}}<input id="ovs" type="number" value="6" min="2" max="50"
    step="0.5"></label>
  <label title="{{web.vdiv_tip}}">
    {{web.vdiv}}<input id="vdiv" class="mono" placeholder="{{web.auto}}"></label>
  <label title="{{web.autoscale_tip}}">
    {{web.autoscale}}<select id="ascale">
    <option value="1">{{web.on}}</option><option value="0">{{web.off}}</option>
    </select></label>
  <label title="{{web.probe_tip}}">
    {{web.probe}}<input id="probe" class="mono" placeholder="-"></label>
  <label title="{{web.max_mem_tip}}">
    {{web.max_mem}}<input id="maxmem" class="mono"
    placeholder="{{web.profile_ph}}"></label>
  <label title="{{web.read_mode_tip}}">
    {{web.read_mode}}<select id="mode"><option>RAW</option><option>NORM</option>
    </select></label>
  <label title="{{web.data_format_tip}}">
    {{web.data_format}}<select id="fmt"><option>WORD</option><option>BYTE</option>
    </select></label>
  <label title="{{web.point_limit_tip}}">
    {{web.point_limit}}<input id="points" class="mono" placeholder="-"></label>
</div>

<div class="advgrp">{{web.grp_analysis}}</div>
<div class="ctl">
  <label title="{{web.kaiser_beta_tip}}">
    {{web.kaiser_beta}}<input id="kbeta" type="number" value="12" min="0"
    max="30" step="0.5"></label>
  <label class="wide" title="{{web.excluded_bands_tip}}">
    {{web.excluded_bands}}
    <input id="excl" class="mono" placeholder="45:55, 95:105"></label>
  <label title="{{web.sinefit_samples_tip}}">
    {{web.sinefit_samples}}<input id="fitmax" class="mono"
    placeholder="{{web.profile_ph}}"></label>
</div>

<div class="advgrp">{{web.grp_link}}</div>
<div class="ctl">
  <label title="{{web.timeout_tip}}">
    {{web.timeout}}<input id="tmo" type="number" value="30" min="1" max="600">
    </label>
  <label title="{{web.block_retries_tip}}">
    {{web.block_retries}}<input id="retr" type="number" value="2" min="0"
    max="20"></label>
  <label title="{{web.fail_limit_tip}}">
    {{web.fail_limit}}<input id="mfail" type="number" value="10" min="0"
    max="999"></label>
</div>

<div class="advgrp">{{web.grp_file}}</div>
<div class="ctl">
  <label title="{{web.sample_rate_tip}}">
    {{web.sample_rate}}<input id="fsin" class="mono"
    placeholder="{{web.from_csv_ph}}"></label>
  <label class="wide">{{web.wave_file}}
    <input id="wfile" type="file" accept=".csv,.npy,.txt"></label>
  <label style="justify-content:flex-end">&nbsp;
    <button id="bupload" type="button" class="btn">{{web.analyze_file}}</button>
    </label>
</div>
<div class="small" id="upnote" style="margin:8px 2px">{{web.upload_note}}</div>

<div class="advgrp">{{web.grp_watch}}</div>
<div class="ctl">
  <label title="{{web.count_tip}}">
    {{web.count}}<input id="cnt" type="number" value="0" min="0"></label>
  <label class="wide" title="{{web.trend_csv_tip}}">
    {{web.trend_csv}}
    <input id="trend" class="mono" placeholder="trend.csv">
    </label>
</div>
<div class="small" style="margin:12px 2px 2px">{{web.adv_note}}</div>
</details>

<div class="actions">
  <button id="bonce" class="btn primary">{{web.measure_once}}</button>
  <button id="bcont" class="btn">{{web.measure_cont}}</button>
  <button id="bstop" class="btn" disabled>{{web.stop}}</button>
  <label class="check"><input type="checkbox" id="fit" checked>
    {{web.sinefit}}</label>
  <label class="check">{{web.interval}}
    <input id="iv" type="number" value="5" min="1" style="width:66px"></label>
  <span class="grow"></span>
  <progress id="pg" value="0" max="1" style="display:none"></progress>
  <span class="stat" id="stat">{{web.ready}}</span>
</div>
</div>
</section>

<div id="limbox"></div>
<div class="kpis" id="kpis"></div>

<section class="card chart">
  <div class="card-head"><h2>{{web.spectrum}}</h2>
    <span class="sub" id="spsub"></span>
    <div class="legend">
      <span><i class="sw1"></i>{{web.legend_spectrum}}</span>
      <span><i class="sw3"></i>{{web.legend_fundamental}}</span>
      <span><i class="sw2"></i>{{web.legend_harmonics}}</span>
      <span><i class="swn"></i>{{web.legend_noise}}</span>
    </div></div>
  <div class="card-body">
    <div class="cv"><canvas id="csp" height="300"></canvas>
      <div id="tip"></div></div>
  </div>
</section>

<section class="card chart">
  <div class="card-head"><h2>{{web.waveform}}</h2>
    <span class="sub">{{web.first_cycles}}</span></div>
  <div class="card-body">
    <div class="cv"><canvas id="cwv" height="190"></canvas></div>
  </div>
</section>

<section class="card">
  <div class="card-head"><h2>{{web.harmonics_card}}</h2></div>
  <div class="card-body"><div class="tablewrap">
  <table id="tbl"><thead><tr><th>{{col.order}}</th><th>{{col.frequency}}</th>
    <th>{{col.vrms}}</th><th>{{col.dbc}}</th><th>{{col.percent}}</th>
    <th>{{col.phase}}</th><th>{{col.note}}</th></tr></thead>
    <tbody></tbody></table></div></div>
</section>

<section class="card" id="warnbox" style="display:none">
  <div class="card-head"><h2>{{web.warnings}}</h2></div>
  <div class="card-body" id="warns"></div>
</section>

<section class="card" id="sweepcard">
  <div class="card-head"><h2>{{web.sweep}}</h2>
    <span class="sub">{{web.sweep_sub}}</span>
    <div class="legend" id="swleg" style="display:none">
      <span><i class="mk k2"></i>H2</span>
      <span><i class="mk k3"></i>H3</span>
      <span><i class="mk k1"></i>THD+N</span>
    </div></div>
  <div class="card-body">
  <div class="ctl">
    <label title="{{web.sweep_source_tip}}">{{web.sweep_source}}
      <select id="swsrc"><option value="1">1</option><option value="2">2</option>
      </select></label>
    <label>{{web.sweep_freq}}<input id="swf" class="mono" value="1000"></label>
    <label title="{{web.sweep_level_tip}}">{{web.sweep_from}}
      <input id="swa" class="mono" value="0.1"></label>
    <label title="{{web.sweep_level_tip}}">{{web.sweep_to}}
      <input id="swb" class="mono" value="1"></label>
    <label>{{web.sweep_steps}}<input id="swn" type="number" value="6" min="2"
      max="50"></label>
    <label title="{{web.sweep_settle_tip}}">{{web.sweep_settle}}
      <input id="sws" type="number" value="0.5" min="0" max="30" step="0.1">
      </label>
    <label title="{{web.sweep_scale_tip}}">{{web.sweep_scale}}
      <select id="swscale">
        <option value="fixed">{{web.sweep_scale_fixed}}</option>
        <option value="follow">{{web.sweep_scale_follow}}</option>
      </select></label>
  </div>
  <div class="actions">
    <button id="bsweep" class="btn primary" disabled>{{web.sweep_run}}</button>
    <span class="grow"></span>
    <span class="stat" id="swstat"></span>
  </div>
  <div class="small" id="swnote" style="margin:4px 2px 0">{{web.sweep_note}}</div>
  <div id="swres" style="display:none;margin-top:14px">
    <div class="cv"><canvas id="csw" height="300"></canvas></div>
    <ul class="swverd" id="swverd"></ul>
    <div class="tablewrap">
    <table id="swtbl"><thead><tr><th>{{web.sw_set}}</th><th>{{web.sw_v1}}</th>
      <th><span class="u">V/div</span></th><th>THD %</th><th>THD+N %</th><th>H2 <span class="u">dBc</span></th><th>H2 <span class="u">&micro;V</span></th>
      <th>H3 <span class="u">dBc</span></th><th>H3 <span class="u">&micro;V</span></th></tr></thead><tbody></tbody></table>
    </div>
    <div class="small" style="margin:8px 2px">{{web.sw_floor_note}}<br>{{web.sw_clip_note}}</div>
    <div class="dl">
      <a href="/api/download/sweep">{{web.dl_sweep_csv}}</a>
      <a href="/api/download/sweep_json">{{web.dl_sweep_json}}</a>
    </div>
  </div>
  </div>
</section>

<section class="card" id="frcard">
  <div class="card-head"><h2>{{web.fr}}</h2>
    <span class="sub">{{web.fr_sub}}</span>
    <div class="legend" id="frleg" style="display:none">
      <span><i class="mk k1"></i>{{web.fr_gain}}</span>
      <span id="frlegph"><i class="mk k2"></i>{{web.fr_phase}}</span>
    </div></div>
  <div class="card-body">
  <div class="ctl">
    <label title="{{web.sweep_source_tip}}">{{web.sweep_source}}
      <select id="frsrc"><option value="1">1</option><option value="2">2</option>
      </select></label>
    <label title="{{web.fr_out_tip}}">{{web.fr_out}}
      <select id="frout"><option value="1">CH1</option><option value="2">CH2</option>
      <option value="3">CH3</option><option value="4">CH4</option></select></label>
    <label title="{{web.fr_in_tip}}">{{web.fr_in}}
      <select id="frin"><option value="0">{{web.fr_none}}</option>
      <option value="1">CH1</option><option value="2" selected>CH2</option>
      <option value="3">CH3</option><option value="4">CH4</option></select></label>
    <label title="{{web.fr_level_tip}}">{{web.fr_level}}
      <input id="frlvl" class="mono" value="0.1"></label>
    <label>{{web.fr_from}}<input id="fra" class="mono" value="20"></label>
    <label>{{web.fr_to}}<input id="frb" class="mono" value="20000"></label>
    <label>{{web.fr_points}}<input id="frn" type="number" value="31" min="2"
      max="200"></label>
    <label title="{{web.fr_atten_tip}}">{{web.fr_atten}}
      <input id="fratt" class="mono" value="1"></label>
    <label title="{{web.fr_settle_tip}}">{{web.sweep_settle}}
      <input id="frs" type="number" value="0.3" min="0" max="30" step="0.1">
      </label>
  </div>
  <div class="actions">
    <button id="bfr" class="btn primary" disabled>{{web.fr_run}}</button>
    <span class="grow"></span>
    <span class="stat" id="frstat"></span>
  </div>
  <div class="small" id="frnote" style="margin:4px 2px 0">{{web.fr_note}}</div>
  <div id="frres" style="display:none;margin-top:14px">
    <div class="cv"><canvas id="cfr" height="320"></canvas></div>
    <ul class="swverd" id="frsum"></ul>
    <details id="frtblbox"><summary class="small" id="frtblsum"></summary>
    <div class="tablewrap">
    <table id="frtbl"><thead><tr><th>{{web.fr_freq}}</th>
      <th>{{web.fr_vin}} <span class="u">rms</span></th>
      <th>{{web.fr_vout}} <span class="u">rms</span></th>
      <th>{{web.fr_gain}} <span class="u">dB</span></th>
      <th>{{web.fr_phase}} <span class="u">&deg;</span></th>
      <th>THD %</th></tr></thead><tbody></tbody></table>
    </div></details>
    <div class="small" style="margin:8px 2px">{{web.fr_clip_note}}</div>
    <div class="dl">
      <a href="/api/download/fresp">{{web.dl_fr_csv}}</a>
      <a href="/api/download/fresp_json">{{web.dl_fr_json}}</a>
    </div>
  </div>
  </div>
</section>

<section class="card">
  <div class="card-head"><h2>{{web.download}}</h2></div>
  <div class="card-body">
    <div class="dl" id="dl">
      <a href="/api/download/pdf">{{web.dl_pdf}}</a>
      <a href="/api/download/txt">{{web.dl_txt}}</a>
      <a href="/api/download/csv">{{web.dl_csv}}</a>
      <a href="/api/download/json">{{web.dl_json}}</a>
      <a href="/api/download/spectrum">{{web.dl_spectrum}}</a>
      <a href="/api/download/wave">{{web.dl_wave}}</a>
    </div>
    <div class="foot" id="hwinfo"></div>
  </div>
</section>
</main>

<div id="busy" class="modal" hidden role="dialog" aria-modal="true"
     aria-labelledby="busyt" aria-describedby="busys">
  <div class="mbox">
    <h3 id="busyt"></h3>
    <div class="mstat" id="busys" aria-live="polite"></div>
    <div class="mbar ind" id="busyb" role="progressbar" aria-labelledby="busyt">
      <div></div></div>
    <div class="mfoot">
      <span class="small" id="busye"></span>
      <span class="grow"></span>
      <button id="busyh" class="btn" type="button">{{web.busy_hide}}</button>
      <button id="busyx" class="btn" type="button">{{web.stop}}</button>
    </div>
  </div>
</div>

<script>
const $=id=>document.getElementById(id);
const S={seq:-1,res:null,busy:false,cont:false};
const T=window.T||{};
const LOCALE=window.LOCALE||'en';
// Look up a translated string; fall back to the key so a missing
// translation is visible rather than silently blank.
const tr=k=>(T[k]===undefined?k:T[k]);
// Fill {placeholders} in a translated string.
function fmt(k,o){return tr(k).replace(/\{(\w+)\}/g,
  (m,n)=>(o&&o[n]!=null)?o[n]:'');}
const num=n=>(n==null||!isFinite(n))?'-':Number(n).toLocaleString(LOCALE);

// ---- theme ---------------------------------------------------------
const ICON_SUN='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"'+
 ' stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4.2"/>'+
 '<path d="M12 2.6v2.2M12 19.2v2.2M4.2 12H2M22 12h-2.2M5.6 5.6l1.6 1.6'+
 'M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6"/></svg>';
const ICON_MOON='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"'+
 ' stroke-width="1.8" stroke-linejoin="round"><path d="M20 13.4A8.2 8.2 0 1 1'+
 ' 10.6 4a6.6 6.6 0 0 0 9.4 9.4Z"/></svg>';
function curTheme(){return document.documentElement.getAttribute('data-theme')
  || (matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');}
function paintThemeIcon(){$('btheme').innerHTML=
  curTheme()==='dark'?ICON_SUN:ICON_MOON;}
$('btheme').onclick=()=>{const n=curTheme()==='dark'?'light':'dark';
  document.documentElement.setAttribute('data-theme',n);
  try{localStorage.setItem('thd-theme',n)}catch(e){}
  paintThemeIcon(); redraw();};
try{const t=localStorage.getItem('thd-theme');
  if(t)document.documentElement.setAttribute('data-theme',t);}catch(e){}
paintThemeIcon();
matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change',()=>{
  if(!document.documentElement.getAttribute('data-theme')){
    paintThemeIcon(); redraw();}});
const cssv=n=>getComputedStyle(document.documentElement)
  .getPropertyValue(n).trim();

// ---- formatting ----------------------------------------------------
function esc(t){return String(t==null?'':t).replace(/[&<>"']/g,
  c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function eng(x,u,nd){ nd=nd||4; u=u||'';
  if(x===null||x===undefined||!isFinite(x))return '-';
  if(x===0)return ('0 '+u).trim();
  const p={'-18':'a','-15':'f','-12':'p','-9':'n','-6':'u','-3':'m','0':'',
    '3':'k','6':'M','9':'G','12':'T'};
  let e=Math.floor(Math.log10(Math.abs(x))/3)*3; e=Math.max(-18,Math.min(12,e));
  let m=x/Math.pow(10,e);
  if(Math.abs(m)>=999.9995&&e<12){e+=3;m=x/Math.pow(10,e);}   // 999.9 -> 1 k
  let t=m.toPrecision(nd);
  if(t.indexOf('.')>=0)t=t.replace(/0+$/,'').replace(/\.$/,''); // decimals only
  return (t+' '+p[e]+u).trim();}
const f2=(x,n)=>(x===null||!isFinite(x))?'-':x.toFixed(n===undefined?2:n);

// ---- drawing helpers ------------------------------------------------
const FONT="11px ui-sans-serif,system-ui,'Segoe UI',Roboto,sans-serif";
const FONTB="600 11px ui-sans-serif,system-ui,'Segoe UI',Roboto,sans-serif";
function prep(cv){const dpr=Math.min(devicePixelRatio||1,2);
  const w=cv.clientWidth,h=cv.clientHeight;
  cv.width=Math.round(w*dpr); cv.height=Math.round(h*dpr);
  const g=cv.getContext('2d'); g.setTransform(dpr,0,0,dpr,0,0);
  g.clearRect(0,0,w,h); return {g,w,h};}

function axes(g,w,h,M,xt,yt,xlab,ylab){
  const gc=cssv('--grid'),mu=cssv('--mut'),fa=cssv('--faint');
  g.strokeStyle=gc; g.lineWidth=1; g.font=FONT; g.fillStyle=mu;
  g.textAlign='right'; g.textBaseline='middle';
  yt.forEach(t=>{const y=Math.round(t.p)+0.5;
    g.beginPath();g.moveTo(M.l,y);g.lineTo(w-M.r,y);g.stroke();
    g.fillText(t.s,M.l-8,y);});
  g.textAlign='center'; g.textBaseline='top';
  xt.forEach(t=>{const x=Math.round(t.p)+0.5;
    g.beginPath();g.moveTo(x,M.t);g.lineTo(x,h-M.b);g.stroke();
    g.fillText(t.s,x,h-M.b+7);});
  g.strokeStyle=cssv('--line'); g.lineWidth=1;
  g.beginPath();g.moveTo(M.l+0.5,M.t);g.lineTo(M.l+0.5,h-M.b+0.5);
  g.lineTo(w-M.r,h-M.b+0.5); g.stroke();
  g.fillStyle=fa;
  if(xlab){g.textAlign='right';g.fillText(xlab,w-M.r,h-M.b+22);}
  if(ylab){g.save();g.translate(12,(M.t+h-M.b)/2);g.rotate(-Math.PI/2);
    g.textAlign='center';g.textBaseline='top';g.fillText(ylab,0,0);g.restore();}}

function niceTicks(a,b,n){const sp=(b-a)/n,mg=Math.pow(10,Math.floor(
  Math.log10(sp))),r=sp/mg; const st=(r<1.5?1:r<3?2:r<7?5:10)*mg;
  const out=[]; for(let v=Math.ceil(a/st)*st; v<=b+st*1e-9; v+=st) out.push(v);
  return out;}

// Translucent version of a CSS colour, for the fill under a trace.
function alphaOf(col,a){const c=col.trim();
  if(c.charAt(0)==='#'){const n=c.length===4
    ? c.slice(1).split('').map(x=>parseInt(x+x,16))
    : [0,2,4].map(i=>parseInt(c.substr(1+i,2),16));
    return 'rgba('+n[0]+','+n[1]+','+n[2]+','+a+')';}
  const m=c.match(/rgba?\(([^)]+)\)/);
  if(m){const p=m[1].split(',').map(s=>s.trim());
    return 'rgba('+p[0]+','+p[1]+','+p[2]+','+a+')';}
  return c;}

// ---- spectrum --------------------------------------------------------
let SP=null, HOVER=null;
function drawSpectrum(){
  const cv=$('csp'); const d=S.res&&S.res.spectrum; if(!cv)return;
  const {g,w,h}=prep(cv);
  if(!d||!d.db||!d.db.length){SP=null;return;}
  const M={l:50,r:14,t:14,b:36};
  const x0=M.l,x1=w-M.r,y0=M.t,y1=h-M.b;
  const fmax=d.fmax, dbmin=-140, dbmax=12;
  const X=f=>x0+(f/fmax)*(x1-x0);
  const Y=v=>y1-((Math.max(v,dbmin)-dbmin)/(dbmax-dbmin))*(y1-y0);
  // axis unit
  let xs=1,xu='Hz'; if(fmax>=1e6){xs=1e-6;xu='MHz'} else if(fmax>=1e3){xs=1e-3;xu='kHz'}
  const xt=niceTicks(0,fmax*xs,6).map(v=>({p:X(v/xs),s:String(+v.toPrecision(4))}));
  const yt=[]; for(let v=dbmin;v<=0;v+=20) yt.push({p:Y(v),s:String(v)});
  axes(g,w,h,M,xt,yt,fmt('plot.frequency',{unit:xu}),tr('plot.level'));

  g.save(); g.beginPath(); g.rect(x0,y0,x1-x0,y1-y0); g.clip();
  const n=d.db.length;
  const px=i=>x0+(i/(n-1))*(x1-x0);
  // filled area under the trace, so the noise floor reads as a band
  const s1=cssv('--s1');
  const grad=g.createLinearGradient(0,y0,0,y1);
  grad.addColorStop(0,alphaOf(s1,.26)); grad.addColorStop(1,alphaOf(s1,.02));
  g.fillStyle=grad; g.beginPath(); g.moveTo(px(0),y1);
  for(let i=0;i<n;i++) g.lineTo(px(i),Y(d.db[i]));
  g.lineTo(px(n-1),y1); g.closePath(); g.fill();
  // noise floor
  if(isFinite(d.nf)){g.strokeStyle=cssv('--mut');g.lineWidth=1;
    g.setLineDash([5,4]);g.beginPath();g.moveTo(x0,Y(d.nf));g.lineTo(x1,Y(d.nf));
    g.stroke();g.setLineDash([]);}
  // trace
  g.strokeStyle=s1; g.lineWidth=1.1; g.lineJoin='round';
  g.beginPath();
  for(let i=0;i<n;i++){const x=px(i),y=Y(d.db[i]); i?g.lineTo(x,y):g.moveTo(x,y);}
  g.stroke();
  // crosshair while the pointer is over the plot
  if(HOVER!==null&&HOVER>=0&&HOVER<n){
    g.strokeStyle=alphaOf(cssv('--fg'),.28); g.lineWidth=1;
    g.setLineDash([3,3]); g.beginPath();
    g.moveTo(Math.round(px(HOVER))+0.5,y0);
    g.lineTo(Math.round(px(HOVER))+0.5,y1); g.stroke(); g.setLineDash([]);
    g.fillStyle=s1; g.beginPath();
    g.arc(px(HOVER),Y(d.db[HOVER]),2.8,0,7); g.fill();}
  // fundamental
  const sfc=cssv('--surface');
  g.fillStyle=cssv('--s3'); g.strokeStyle=sfc; g.lineWidth=1.6;
  g.beginPath(); g.arc(X(d.f0),Y(0),4.6,0,7); g.fill(); g.stroke();
  // harmonics (triangles) + the labelled ones
  g.fillStyle=cssv('--s2');
  (d.harm||[]).forEach(hh=>{const x=X(hh.f),y=Y(hh.db);
    g.beginPath();g.moveTo(x-4.6,y-7);g.lineTo(x+4.6,y-7);g.lineTo(x,y-0.5);
    g.closePath();g.fill();g.stroke();});
  g.restore();
  g.fillStyle=cssv('--fg'); g.font=FONTB; g.textAlign='center';
  g.textBaseline='bottom';
  g.fillText('f0',X(d.f0),Y(0)-8);
  g.fillStyle=cssv('--s2');
  (d.harm||[]).filter(hh=>hh.lab).forEach(hh=>{
    g.fillText('H'+hh.k,X(hh.f),Y(hh.db)-10);});
  SP={x0,x1,y0,y1,fmax,n,d,X,Y};
}
(function(){const cv=$('csp'),tip=$('tip');
 const hide=()=>{tip.style.display='none';
   if(HOVER!==null){HOVER=null;drawSpectrum();}};
 cv.addEventListener('pointermove',e=>{ if(!SP){hide();return;}
  const r=cv.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;
  if(x<SP.x0||x>SP.x1||y<SP.y0||y>SP.y1){hide();return;}
  const i=Math.round((x-SP.x0)/(SP.x1-SP.x0)*(SP.n-1));
  if(i!==HOVER){HOVER=i;drawSpectrum();}
  const f=(i/(SP.n-1))*SP.fmax, db=SP.d.db[i];
  tip.innerHTML='<b>'+eng(f,'Hz',5)+'</b><br>'+f2(db,1)+' dBc';
  tip.style.display='block';
  tip.style.left=Math.min(x+14,cv.clientWidth-tip.offsetWidth-4)+'px';
  tip.style.top=Math.max(y-46,2)+'px';});
 cv.addEventListener('pointerleave',hide);})();

// ---- waveform ---------------------------------------------------------
function drawWave(){
  const cv=$('cwv'); const d=S.res&&S.res.wave; const {g,w,h}=prep(cv);
  if(!d||!d.v||!d.v.length)return;
  const M={l:54,r:14,t:12,b:34},x0=M.l,x1=w-M.r,y0=M.t,y1=h-M.b;
  let lo=Math.min.apply(null,d.v),hi=Math.max.apply(null,d.v);
  const pad=(hi-lo)*0.08||1e-6; lo-=pad; hi+=pad;
  const Tspan=d.t_span; let ts=1,tu='s';
  if(Tspan<1e-6){ts=1e9;tu='ns'} else if(Tspan<1e-3){ts=1e6;tu='us'}
  else if(Tspan<1){ts=1e3;tu='ms'}
  const X=i=>x0+(i/(d.v.length-1))*(x1-x0);
  const Y=v=>y1-((v-lo)/(hi-lo))*(y1-y0);
  const xt=niceTicks(0,Tspan*ts,5).map(v=>({p:x0+(v/(Tspan*ts))*(x1-x0),
    s:String(+v.toPrecision(3))}));
  const yt=niceTicks(lo,hi,4).map(v=>({p:Y(v),s:eng(v,'V',3)}));
  axes(g,w,h,M,xt,yt,fmt('plot.time',{unit:tu}),'');
  g.save();g.beginPath();g.rect(x0,y0,x1-x0,y1-y0);g.clip();
  // zero line, when it is inside the window
  if(lo<0&&hi>0){g.strokeStyle=alphaOf(cssv('--fg'),.22);g.lineWidth=1;
    g.setLineDash([4,4]);g.beginPath();
    g.moveTo(x0,Math.round(Y(0))+0.5);g.lineTo(x1,Math.round(Y(0))+0.5);
    g.stroke();g.setLineDash([]);}
  const s1=cssv('--s1');
  const base=Math.min(y1,Math.max(y0,Y(Math.max(lo,Math.min(hi,0)))));
  const grad=g.createLinearGradient(0,y0,0,y1);
  grad.addColorStop(0,alphaOf(s1,.20)); grad.addColorStop(1,alphaOf(s1,.02));
  g.fillStyle=grad; g.beginPath(); g.moveTo(X(0),base);
  d.v.forEach((v,i)=>g.lineTo(X(i),Y(v)));
  g.lineTo(X(d.v.length-1),base); g.closePath(); g.fill();
  g.strokeStyle=s1;g.lineWidth=1.7;g.lineJoin='round';g.beginPath();
  d.v.forEach((v,i)=>{i?g.lineTo(X(i),Y(v)):g.moveTo(X(i),Y(v));});
  g.stroke();g.restore();}

function redraw(){drawSpectrum();drawWave();drawSweep();drawFresp();}
addEventListener('resize',()=>{clearTimeout(window._rt);
  window._rt=setTimeout(redraw,120);});

// ---- show a result ----------------------------------------------------
function show(r){
  S.res=r; const m=r.summary;
  const K=[['THD (F)',f2(m.thd_f_pct,4)+' %',f2(m.thd_f_db,1)+' dB',1],
    ['THD+N',f2(m.thdn_f_pct,4)+' %',f2(m.thdn_f_db,1)+' dB'],
    ['f0',eng(m.f0_hz,'Hz',7),''],
    ['V1',eng(m.v1_rms,'Vrms',4),eng(m.v1_peak,'Vpk',3)],
    ['SINAD',f2(m.sinad_db,1)+' dB',''],
    ['SNR',f2(m.snr_db,1)+' dB',''],
    ['ENOB',f2(m.enob_bits,2)+' bit',''],
    ['SFDR',f2(m.sfdr_db,1)+' dBc',eng(m.sfdr_freq_hz,'Hz',4)]];
  if(r.fit)K.push([tr('web.kpi_fit'),f2(r.fit.thd_f_pct,4)+' %',
    tr('web.sinefit')]);
  $('kpis').innerHTML=K.map(k=>'<div class="kpi'+(k[3]?' lead':'')+
    '"><div class="k">'+esc(k[0])+
    '</div><div class="v">'+k[1]+'</div><div class="s">'+k[2]+'</div></div>'
    ).join('');
  $('spsub').textContent=fmt('web.spsub',{points:num(m.points),
    rate:eng(m.sample_rate_hz,'Sa/s',4),cycles:f2(m.cycles,0),
    bin:eng(m.bin_hz,'Hz',3),window:m.window});
  const tb=$('tbl').querySelector('tbody');
  let rows='<tr><td>1 ('+esc(tr('report.fundamental_short'))+')</td><td>'+
    eng(m.f0_hz,'Hz')+'</td><td>'+eng(m.v1_rms,'V')+
    '</td><td>0.00</td><td>100.000</td><td>0.0</td><td></td></tr>';
  m.harmonics.forEach(hh=>{rows+='<tr'+(hh.excluded?' class="ex"':'')+'><td>'+
    hh.order+'</td><td>'+eng(hh.freq_hz,'Hz')+'</td><td>'+eng(hh.vrms,'V')+
    '</td><td>'+f2(hh.dbc)+'</td><td>'+f2(hh.percent,4)+'</td><td>'+
    f2(hh.phase_deg,1)+'</td><td>'+esc(hh.folded?tr('note.folded'):
    (hh.excluded?tr('note.excluded'):''))+'</td></tr>';});
  tb.innerHTML=rows;
  const ws=m.warnings||[];
  $('warnbox').style.display=ws.length?'':'none';
  $('warns').innerHTML=ws.map(x=>'<div class="wrow">'+esc(x)+'</div>').join('');
  const lim=parseFloat($('lim').value);
  const ok=m.thd_f_pct<=lim;
  $('limbox').innerHTML=isFinite(lim)?('<div class="verdict fade '+
    (ok?'ok':'no')+'"><span class="tag">'+
    esc(ok?tr('verdict.pass'):tr('verdict.fail'))+'</span><span>'+
    fmt('report.limit_html',{limit:lim})+' &middot; '+
    fmt('report.measured',{value:f2(m.thd_f_pct,5)})+'</span></div>'):'';
  redraw();}

// ---- server ------------------------------------------------------------
async function api(p,body){const o=body?{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{};
  const r=await fetch(p,o); if(!r.ok)throw new Error(await r.text());
  return r.json();}
const fail=e=>{$('stat').textContent=tr('web.error')+': '+e.message;};

// ---- progress dialog ----------------------------------------------------
// One dialog for every wait: a request the page itself is waiting on
// ('client'), or a job the server reports in /api/state ('server': a
// measurement, a sweep, a file).  Continuous measurement is left out on
// purpose: it never ends, and its results have to stay in view.  The
// dialog shows up after 250 ms, so a quick request does not flash it.
const MB={src:null,id:null,hid:null,t0:0,pct:null,tick:null,show:null,
  focus:null};
function mbBar(frac){const b=$('busyb'),f=b.firstElementChild;
  if(frac==null||!isFinite(frac)){b.classList.add('ind');f.style.width='';
    b.removeAttribute('aria-valuenow');MB.pct=null;return;}
  const p=Math.max(0,Math.min(100,Math.round(frac*100)));
  b.classList.remove('ind');f.style.width=p+'%';MB.pct=p;
  b.setAttribute('aria-valuemin','0');b.setAttribute('aria-valuemax','100');
  b.setAttribute('aria-valuenow',String(p));}
function mbText(s){$('busys').textContent=s||tr('web.busy_wait');}
function mbOpen(src,title,o){o=o||{};
  MB.src=src;MB.t0=Date.now();
  $('busyt').textContent=title;mbText(o.text);mbBar(null);
  $('busyx').style.display=o.stop?'':'none';$('busyx').disabled=false;
  $('busyh').style.display=o.hide?'':'none';
  clearTimeout(MB.show);clearInterval(MB.tick);
  const up=()=>{$('busye').textContent=fmt('web.busy_elapsed',
    {s:Math.round((Date.now()-MB.t0)/1000)})+
    (MB.pct!=null?'  ·  '+MB.pct+' %':'');};
  up();MB.tick=setInterval(up,500);
  const go=()=>{if(MB.src!==src||!$('busy').hidden)return;
    MB.focus=document.activeElement;$('busy').hidden=false;
    const b=o.stop?$('busyx'):(o.hide?$('busyh'):null);if(b)b.focus();};
  if(o.now)go();else MB.show=setTimeout(go,250);}
function mbClose(src){if(src&&MB.src!==src)return;
  clearTimeout(MB.show);clearInterval(MB.tick);
  const was=!$('busy').hidden;$('busy').hidden=true;MB.src=null;MB.pct=null;
  if(was&&MB.focus&&MB.focus.focus){try{MB.focus.focus();}catch(e){}}}
// Run a request with the dialog up; it closes whatever the outcome.
async function waiting(title,fn,text){mbOpen('client',title,{text:text});
  try{return await fn();}finally{mbClose('client');}}
$('busyx').onclick=()=>{$('busyx').disabled=true;mbText(tr('web.busy_stopping'));
  api('/api/stop',{}).then(poll).catch(fail);};
$('busyh').onclick=()=>{MB.hid=MB.id;mbClose();};
addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('busy').hidden&&
  $('busyh').style.display!=='none')$('busyh').click();});
// Open, update or close the dialog for the job /api/state reports.
const TASK_TITLE={measure:'web.busy_measure',sweep:'web.busy_sweep',
  file:'web.busy_file',fresp:'web.busy_fresp'};
function mbFromState(st){
  if(MB.src==='client')return;       // a request of the page's own has it
  const job=(st.busy&&TASK_TITLE[st.task])?st.task:null;
  if(!job){if(MB.src==='server')mbClose('server');MB.id=null;return;}
  const id=job+':'+st.task_id;
  if(MB.hid===id)return;             // sent to the background for this run
  if(MB.id!==id||MB.src!=='server'){MB.id=id;
    mbOpen('server',tr(TASK_TITLE[job]),{stop:job!=='file',hide:true});}
  const pr=st.progress||[0,0],rd=pr[1]>1?pr[0]/pr[1]:null;
  if(job==='sweep'&&st.sweep&&st.sweep.n){
    mbBar((st.sweep.i+(rd||0))/st.sweep.n);
    mbText(fmt('web.sweep_progress',{i:st.sweep.i,n:st.sweep.n})+
      '  ·  '+st.status);}
  else if(job==='fresp'&&st.fresp&&st.fresp.n){
    mbBar((st.fresp.i+(rd||0))/st.fresp.n);
    mbText(fmt('web.fr_progress',{i:st.fresp.i,n:st.fresp.n})+
      '  ·  '+st.status);}
  else{mbBar(rd);mbText(st.status);}}

// Every command-line option has a control here.  The keys are exactly the
// names the server's cfg dictionary uses.
function cfg(){const num=id=>{const v=parseFloat($(id).value);
  return isFinite(v)?v:null;};
  const txt=id=>{const t=($(id).value||'').trim();return t?t:null;};
  return {
    // --- basic (the visible row) ---
    ch:+$('ch').value, acq:$('acq').value, averages:+$('avg').value,
    coupling:$('coup').value, bwlimit:$('bwl').value, f0:num('f0'),
    cycles:+$('cycles').value, harmonics:+$('harm').value,
    window:$('win').value, hp:num('hp'), bw:num('bw'), limit:num('lim'),
    sinefit:$('fit').checked, interval:+$('iv').value,
    // --- instrument setup ---
    auto:$('auto_setup').value==='1',            // --auto
    oversample:num('ovs'),                       // --oversample
    vdiv:num('vdiv'),                            // --vdiv
    autoscale:$('ascale').value==='1',           // --no-autoscale
    probe:num('probe'),                          // --probe
    max_mem:num('maxmem'),                       // --max-mem
    mode:$('mode').value,                        // --mode
    fmt:$('fmt').value,                          // --fmt
    points:num('points'),                        // --points
    // --- analysis ---
    kaiser_beta:num('kbeta'),                    // --kaiser-beta
    exclude:txt('excl'),                         // --exclude
    sinefit_max:num('fitmax'),                   // --sinefit-max
    // --- link ---
    timeout:num('tmo'),                          // --timeout
    retries:num('retr'),                         // --retries
    max_fail:num('mfail'),                       // --max-fail
    // --- continuous measurement ---
    count:num('cnt'),                            // --count
    trend:txt('trend'),                          // --trend
    // --- analysis from a file ---
    fs:num('fsin')};}                            // --fs

function fillLanguages(code){
  const sel=$('lang'), list=window.LANGS||[];
  if(!list.length){sel.style.display='none';return;}
  sel.innerHTML=list.map(l=>'<option value="'+esc(l.code)+'"'+
    (l.code===code?' selected':'')+'>'+esc(l.name)+'</option>').join('');
  sel.onchange=async()=>{
    const want=sel.value;
    $('stat').textContent=tr('web.language_switching');
    // stays up until the page reloads in the new language
    mbOpen('client',tr('web.busy_language'),{now:true});
    try{await api('/api/settings',{language:want});}
    catch(e){mbClose('client');return fail(e);}
    location.reload();};}

function applySettings(st){
  const se=st.settings||{};
  $('recent').innerHTML=(se.recent||[]).map(r=>'<option value="'+
    r.replace(/"/g,'&quot;')+'">').join('');
  if(!$('res').value&&se.resource)$('res').value=se.resource;
  $('auto').checked=!!se.autoconnect;
  const m=se.measure||{};
  const put=(id,v)=>{if(v!==null&&v!==undefined&&v!=='')$(id).value=v;};
  const sel=(id,v)=>{if(v)$(id).value=v;};
  const flag=(id,v,on,off)=>{if(v!==null&&v!==undefined)
    $(id).value=v?(on||'1'):(off||'0');};
  put('ch',m.ch); put('avg',m.averages); put('f0',m.f0);
  put('cycles',m.cycles); put('harm',m.harmonics); put('hp',m.hp);
  put('bw',m.bw); put('lim',m.limit); put('iv',m.interval);
  sel('acq',m.acq); sel('coup',m.coupling); sel('bwl',m.bwlimit);
  sel('win',m.window);
  if(m.sinefit!==null&&m.sinefit!==undefined)$('fit').checked=!!m.sinefit;
  // advanced fields
  put('ovs',m.oversample); put('vdiv',m.vdiv); put('probe',m.probe);
  put('maxmem',m.max_mem); put('points',m.points);
  put('kbeta',m.kaiser_beta); put('excl',m.exclude); put('fitmax',m.sinefit_max);
  put('tmo',m.timeout); put('retr',m.retries); put('mfail',m.max_fail);
  put('cnt',m.count); put('trend',m.trend); put('fsin',m.fs);
  sel('mode',m.mode); sel('fmt',m.fmt);
  flag('auto_setup',m.auto); flag('ascale',m.autoscale);
  // open the advanced section when a stored advanced value differs
  if(!S.advTouched){
    const adv=['oversample','vdiv','probe','max_mem','points','kaiser_beta',
      'exclude','sinefit_max','timeout','retries','max_fail','count','trend',
      'mode','fmt','auto','autoscale'];
    const changed=adv.some(k=>m[k]!==null&&m[k]!==undefined&&m[k]!=='');
    if(changed)$('advbox').open=true;}
  $('cfgnote').textContent=st.settings_error
    ? fmt('web.settings_warning',{error:st.settings_error})
    : fmt('web.settings_stored',{path:st.settings_path||'-'});
  $('cfgnote').style.color=st.settings_error?'var(--bad)':'var(--mut)';}

async function saveSettings(msg){
  try{
    const r=await api('/api/settings',{resource:$('res').value.trim(),
      autoconnect:$('auto').checked, measure:cfg()});
    applySettings({settings:r.settings,settings_path:r.path,
      settings_error:r.error});
    $('stat').textContent=r.error?(tr('web.error')+': '+r.error)
      :(msg||tr('web.saved'));
  }catch(e){fail(e);}}

$('bsave').onclick=()=>saveSettings();
$('auto').onchange=()=>saveSettings($('auto').checked
  ? tr('web.autoconnect_on') : tr('web.autoconnect_off'));
$('advbox').addEventListener('toggle',()=>{S.advTouched=true;});

$('bconn').onclick=async()=>{ try{
  if(!S.connected){
    $('stat').textContent=tr('web.connecting');
    await waiting(tr('web.busy_connect'),()=>api('/api/connect',
      {resource:$('res').value,timeout:parseFloat($('tmo').value)||null}),
      $('res').value);
  } else await waiting(tr('web.busy_disconnect'),
    ()=>api('/api/disconnect',{}));
  }catch(e){fail(e);} poll();};
$('bsim').onclick=()=>{$('res').value=
  'sim:f0=1000,h2=-62,h3=-55,h5=-70,noise=3e-5,bits=8,hres=4';
  if(!S.connected)$('bconn').click();};

function fillDemos(list){
  const sel=$('demo'); if(!list||!list.length){sel.style.display='none';return;}
  S.demos=list;
  sel.innerHTML='<option value="">'+esc(tr('web.demo_placeholder'))+
    '</option>'+list.map(
    d=>'<option value="'+esc(d.name)+'">'+esc(d.title)+'</option>').join('');
  sel.style.display='';
  sel.onchange=async()=>{
    const n=sel.value; if(!n)return;
    try{
      $('res').value='demo:'+n;
      $('stat').textContent=tr('web.loading_demo');
      await waiting(tr('web.busy_demo'),async()=>{
        if(S.connected)await api('/api/disconnect',{});
        await api('/api/connect',{resource:'demo:'+n,
          timeout:parseFloat($('tmo').value)||null});},
        sel.options[sel.selectedIndex].text);
    }catch(e){fail(e);}
    poll();};}

function demoNote(st){
  const el=$('demonote');
  const n=(st.resource||'').toLowerCase().startsWith('demo')
    ? (st.resource.split(':')[1]||'').trim() : '';
  const d=(S.demos||[]).filter(x=>x.name===n)[0];
  if(!st.connected||!d){el.style.display='none';return;}
  let txt='<b>'+esc(d.title)+'</b> &middot; '+esc(d.description);
  const tb=d.expected_thd_pct_by_harmonics||{};
  const h=parseInt($('harm').value||'20',10);
  let key=null;
  for(const k in tb) if(key===null||Math.abs(k-h)<Math.abs(key-h))key=k;
  const exp=(key!==null)?tb[key]:d.expected_thd_pct;
  if(exp!=null)
    txt+=' <b>'+esc(fmt('web.demo_expected',{n:key,
      value:Number(exp).toFixed(5)}))+'</b>';
  el.innerHTML=txt; el.style.display='';}

$('bonce').onclick=()=>api('/api/measure',
  Object.assign(cfg(),{continuous:false})).then(poll).catch(fail);
$('bcont').onclick=()=>api('/api/measure',
  Object.assign(cfg(),{continuous:true})).then(poll).catch(fail);
$('bstop').onclick=()=>api('/api/stop',{}).then(poll);
$('bupload').onclick=async()=>{
  const f=$('wfile').files&&$('wfile').files[0];
  if(!f){$('upnote').textContent=tr('web.pick_file');
    $('upnote').style.color='var(--bad)';return;}
  const c=cfg(); const fsv=parseFloat($('fsin').value);
  if(isFinite(fsv))c.fs=fsv;
  $('upnote').style.color='';
  $('upnote').textContent=fmt('web.uploading',{name:f.name,
    mb:(f.size/1048576).toFixed(1)});
  $('stat').textContent=tr('web.analyzing_file');
  try{
    const j=await waiting(tr('web.busy_file'),async()=>{
      const r=await fetch('/api/upload',{method:'POST',body:f,headers:{
        'Content-Type':'application/octet-stream',
        'X-Filename':encodeURIComponent(f.name).replace(/%20/g,' '),
        'X-Config':JSON.stringify(c)}});
      const j=await r.json();
      if(!r.ok)throw new Error(j.error||('HTTP '+r.status));
      return j;}, fmt('web.uploading',{name:f.name,
        mb:(f.size/1048576).toFixed(1)}));
    $('upnote').textContent=fmt('web.upload_done',{name:f.name,
      points:num(j.points),rate:eng(j.sample_rate,'Sa/s'),
      thd:j.thd_f_pct.toFixed(5)});
  }catch(e){$('upnote').textContent=tr('web.error')+': '+e.message;
    $('upnote').style.color='var(--bad)';}
  poll();};

$('brelink').onclick=()=>waiting(tr('web.busy_relink'),
  ()=>api('/api/reconnect',{})).then(poll).catch(fail);

// ---- restart --------------------------------------------------------
// The process re-executes itself (os.execv); the page polls /healthz
// until the server answers again, then reloads.
let restarting=false;
$('brestart').onclick=async()=>{
  if(!confirm(tr('web.restart_confirm')))return;
  restarting=true;
  $('brestart').disabled=true;
  $('dot').className='dot warn';
  $('stat').textContent=tr('web.restarting');
  mbOpen('client',tr('web.busy_restart'),{now:true,
    text:tr('web.busy_restart_note')});
  try{await api('/api/restart',{});}
  catch(e){restarting=false;$('brestart').disabled=false;mbClose('client');
    return fail(e);}
  const t0=Date.now();
  const waitBack=async()=>{
    if(Date.now()-t0>60000){
      mbClose('client');
      $('stat').textContent=tr('web.restart_timeout');
      $('dot').className='dot err';$('brestart').disabled=false;
      restarting=false;return;}
    try{
      const r=await fetch('/healthz',{cache:'no-store'});
      if(r.ok){location.reload();return;}
    }catch(e){/* not up yet */}
    setTimeout(waitBack,500);};
  setTimeout(waitBack,900);};

// ---- level sweep -----------------------------------------------------
const SW={seq:-1,data:null};
$('bsweep').onclick=()=>{const n=id=>parseFloat($(id).value);
  api('/api/sweep',Object.assign(cfg(),{continuous:false,sweep:{
    source:+$('swsrc').value,freq:n('swf'),start:n('swa'),stop:n('swb'),
    steps:parseInt($('swn').value,10),settle:n('sws'),
    scale:$('swscale').value}}))
  .then(poll).catch(fail);};

function showSweep(d){SW.data=d;
  const has=!!(d&&d.points&&d.points.length);
  $('swres').style.display=has?'':'none';
  $('swleg').style.display=has?'':'none';
  if(!has)return;
  const cell=h=>!h?'<td>-</td><td>-</td>':
    '<td class="mono'+(h.measured?'':' nm')+'">'+f2(h.dbc,1)+
    (h.measured?'':'*')+'</td><td class="mono'+(h.measured?'':' nm')+'">'+
    f2(h.vrms*1e6,1)+'</td>';
  const sus=new Set(d.suspect||[]);
  $('swtbl').tBodies[0].innerHTML=d.points.map((p,j)=>
    '<tr'+(p.clipped||sus.has(j)?' class="clip"':'')+'><td class="mono">'+
    (p.clipped?'! ':sus.has(j)?'? ':'')+eng(p.set_vrms,'V',3)+'</td>'+
    '<td class="mono">'+eng(p.v1_rms,'V',4)+'</td>'+
    '<td class="mono">'+(p.vdiv!=null?eng(p.vdiv,'V',3):'-')+'</td>'+
    '<td class="mono">'+f2(p.thd_f_pct,4)+'</td>'+
    '<td class="mono">'+f2(p.thdn_f_pct,4)+'</td>'+
    cell(p.harmonics['2'])+cell(p.harmonics['3'])+'</tr>').join('');
  $('swverd').innerHTML=(d.notes||[]).map(n=>
    '<li class="mixed"><b>'+esc(n)+'</b></li>').join('')+
    (d.summary||[]).map((row,i)=>
    '<li class="'+esc(row.verdict)+'">'+esc((d.verdicts||[])[i]||'')+'</li>'
    ).join('');
  drawSweep();}

function drawSweep(){
  const cv=$('csw'),d=SW.data;
  if(!cv||!d||!d.points||!d.points.length||$('swres').style.display==='none')
    return;
  const {g,w,h}=prep(cv);
  const P=d.points.filter(p=>p.v1_rms>0);
  if(!P.length)return;
  const M={l:54,r:14,t:14,b:38},x0=M.l,x1=w-M.r,y0=M.t,y1=h-M.b;
  let xa=Math.min(...P.map(p=>p.v1_rms)),xb=Math.max(...P.map(p=>p.v1_rms));
  if(xb<xa*1.2){xa/=1.5;xb*=1.5;}
  const la=Math.log10(xa)-0.06,lb=Math.log10(xb)+0.06;
  const db=p=>20*Math.log10(Math.max(p.thdn_f_pct/100,1e-12));
  const ser=[['2','--s2'],['3','--s3']];
  const ys=[];
  P.forEach(p=>{ser.forEach(([k])=>{const q=p.harmonics[k];
    if(q&&q.measured&&isFinite(q.dbc))ys.push(q.dbc);});
    if(p.thdn_f_pct>0)ys.push(db(p));});
  if(!ys.length)return;
  const lo=Math.floor((Math.min(...ys)-3)/10)*10,
        hi=Math.ceil((Math.max(...ys)+3)/10)*10;
  const X=v=>x0+(Math.log10(v)-la)/(lb-la)*(x1-x0);
  // a harmonic lost in the noise can read absurdly low: it is drawn on
  // the bottom edge (hollow) instead of stretching the axis
  const Y=v=>y1-(Math.max(lo,Math.min(hi,v))-lo)/(hi-lo)*(y1-y0);
  const xt=[];
  for(let e=Math.floor(la);e<=Math.ceil(lb);e++)[1,2,5].forEach(m=>{
    const v=m*Math.pow(10,e),l=Math.log10(v);
    if(l>=la&&l<=lb)xt.push({p:X(v),s:eng(v,'V',3)});});
  const yt=niceTicks(lo,hi,5).map(v=>({p:Y(v),s:String(Math.round(v))}));
  axes(g,w,h,M,xt,yt,tr('web.sw_xlab'),'dBc');
  g.save();g.beginPath();g.rect(x0,y0,x1-x0,y1-y0);g.clip();
  const trace=(pts,col,dash)=>{if(pts.length<1)return;
    g.strokeStyle=col;g.lineWidth=1.8;g.setLineDash(dash||[]);g.beginPath();
    pts.forEach((q,i)=>{i?g.lineTo(X(q[0]),Y(q[1])):g.moveTo(X(q[0]),Y(q[1]));});
    g.stroke();g.setLineDash([]);
    pts.forEach(q=>{g.beginPath();g.arc(X(q[0]),Y(q[1]),3.6,0,2*Math.PI);
      if(q[2]){g.fillStyle=col;g.fill();}
      else{g.fillStyle=cssv('--surface');g.fill();g.lineWidth=1.5;
        g.strokeStyle=col;g.stroke();}});};
  trace(P.filter(p=>p.thdn_f_pct>0).map(p=>[p.v1_rms,db(p),true]),
        cssv('--s1'),[5,4]);
  ser.forEach(([k,c])=>trace(P.filter(p=>p.harmonics[k]).map(p=>
    [p.v1_rms,p.harmonics[k].dbc,p.harmonics[k].measured]),cssv(c)));
  g.restore();}

// ---- frequency response -----------------------------------------------
const FR={seq:-1,data:null};
$('bfr').onclick=()=>{const n=id=>parseFloat($(id).value);
  api('/api/fresp',Object.assign(cfg(),{continuous:false,fresp:{
    source:+$('frsrc').value,out:+$('frout').value,inp:+$('frin').value,
    level:n('frlvl'),start:n('fra'),stop:n('frb'),
    points:parseInt($('frn').value,10),atten:n('fratt'),settle:n('frs')}}))
  .then(poll).catch(fail);};

const hz=f=>eng(f,'Hz',4);
function showFresp(d){FR.data=d;
  const has=!!(d&&d.points&&d.points.length);
  $('frres').style.display=has?'':'none';
  $('frleg').style.display=has?'':'none';
  if(!has)return;
  $('frlegph').style.display=d.input?'':'none';
  $('frtbl').tBodies[0].innerHTML=d.points.map(p=>
    '<tr'+(p.clipped?' class="clip"':'')+'><td class="mono">'+
    (p.clipped?'! ':'')+hz(p.freq_hz)+'</td>'+
    '<td class="mono">'+eng(p.vin_rms,'V',4)+'</td>'+
    '<td class="mono">'+eng(p.vout_rms,'V',4)+'</td>'+
    '<td class="mono">'+(p.gain_db>=0?'+':'')+f2(p.gain_db,2)+'</td>'+
    '<td class="mono">'+(p.phase_deg==null?'-':
      f2(Math.abs(p.phase_deg)<0.05?0:p.phase_deg,1))+'</td>'+
    '<td class="mono">'+f2(p.thd_f_pct,4)+'</td></tr>').join('');
  $('frtblsum').textContent=fmt('web.fr_table',{n:d.points.length});
  $('frsum').innerHTML=(d.error?'<li class="fixed"><b>'+esc(d.error)+
    '</b></li>':'')+(d.summary_text||[]).map(s=>
    '<li class="tracks">'+esc(s)+'</li>').join('');
  drawFresp();}

function drawFresp(){
  const cv=$('cfr'),d=FR.data;
  if(!cv||!d||!d.points||!d.points.length||$('frres').style.display==='none')
    return;
  const P=d.points.filter(p=>isFinite(p.gain_db)&&p.freq_hz>0)
    .sort((a,b)=>a.freq_hz-b.freq_hz);
  if(!P.length)return;
  const {g,w,h}=prep(cv);
  const ph=P.some(p=>p.phase_deg!=null);
  const M={l:54,r:ph?46:14,t:14,b:38},x0=M.l,x1=w-M.r,y0=M.t,y1=h-M.b;
  let fa=P[0].freq_hz,fb=P[P.length-1].freq_hz;
  if(fb<fa*1.5){fa/=1.5;fb*=1.5;}
  const la=Math.log10(fa),lb=Math.log10(fb);
  const s=d.summary||{},ref=s.ref_gain_db;
  const ys=P.map(p=>p.gain_db);
  if(ref!=null)ys.push(ref-3);
  let lo=Math.min(...ys),hi=Math.max(...ys);
  // at least 6 dB tall, so a flat response does not fill the plot with noise
  const mid=(lo+hi)/2; if(hi-lo<6){lo=mid-3;hi=mid+3;}
  const pad=(hi-lo)*0.08; lo-=pad; hi+=pad;
  const X=f=>x0+(Math.log10(f)-la)/(lb-la)*(x1-x0);
  const Y=v=>y1-(v-lo)/(hi-lo)*(y1-y0);
  const YP=v=>y1-(v+180)/360*(y1-y0);
  // 1-2-5 labels where a decade has the room, decades only where not
  const dec=(x1-x0)/Math.max(lb-la,1e-9),ms=dec>=170?[1,2,5]:dec>=90?[1,3]:[1];
  const xt=[];
  for(let e=Math.floor(la);e<=Math.ceil(lb);e++)ms.forEach(m=>{
    const v=m*Math.pow(10,e),l=Math.log10(v);
    if(l>=la-1e-9&&l<=lb+1e-9)xt.push({p:X(v),s:hz(v).replace(' ','')});});
  const yt=niceTicks(lo,hi,6).map(v=>({p:Y(v),
    s:(Math.abs(v)<1e-9?0:+v.toFixed(2)).toString()}));
  axes(g,w,h,M,xt,yt,tr('web.fr_xlab'),tr('web.fr_ylab'));
  if(ph){g.fillStyle=cssv('--s2');g.font=FONT;g.textAlign='left';
    g.textBaseline='middle';
    [-180,-90,0,90,180].forEach(v=>g.fillText(v+'°',x1+6,YP(v)));}
  g.save();g.beginPath();g.rect(x0,y0,x1-x0,y1-y0);g.clip();
  const mu=cssv('--mut');
  if(ref!=null){g.strokeStyle=mu;g.lineWidth=1;g.setLineDash([4,3]);
    g.beginPath();g.moveTo(x0,Y(ref-3));g.lineTo(x1,Y(ref-3));g.stroke();
    [['f_low_hz','low_reached'],['f_high_hz','high_reached']].forEach(([k,r])=>{
      if(!s[r]||!s[k])return;const x=X(s[k]);
      g.beginPath();g.moveTo(x,y0);g.lineTo(x,y1);g.stroke();
      // at the foot of the marker: the curve passes through the crossing
      g.setLineDash([]);g.fillStyle=cssv('--fg')||mu;g.font=FONT;
      g.textAlign=x>(x0+x1)/2?'right':'left';g.textBaseline='bottom';
      g.fillText('-3 dB '+hz(s[k]),x+(x>(x0+x1)/2?-5:5),y1-5);
      g.setLineDash([4,3]);});
    g.setLineDash([]);}
  if(ph){const Q=P.filter(p=>p.phase_deg!=null);
    g.strokeStyle=cssv('--s2');g.lineWidth=1.4;g.setLineDash([5,3]);
    g.beginPath();Q.forEach((p,i)=>{const x=X(p.freq_hz),y=YP(p.phase_deg);
      // a jump across +-180 is not drawn as a line through the plot
      if(i&&Math.abs(p.phase_deg-Q[i-1].phase_deg)>180)g.moveTo(x,y);
      else i?g.lineTo(x,y):g.moveTo(x,y);});
    g.stroke();g.setLineDash([]);}
  const s1=cssv('--s1');
  g.strokeStyle=s1;g.lineWidth=2;g.beginPath();
  P.forEach((p,i)=>{i?g.lineTo(X(p.freq_hz),Y(p.gain_db))
    :g.moveTo(X(p.freq_hz),Y(p.gain_db));});
  g.stroke();
  P.forEach(p=>{g.beginPath();g.arc(X(p.freq_hz),Y(p.gain_db),3.4,0,2*Math.PI);
    if(!p.clipped){g.fillStyle=s1;g.fill();}
    else{g.fillStyle=cssv('--surface');g.fill();g.lineWidth=1.5;
      g.strokeStyle=s1;g.stroke();}});
  g.restore();}

async function poll(){
  if(restarting)return;              // the restart runs its own polling
  let st; try{st=await api('/api/state');}
  catch(e){$('dot').className='dot err';
    $('stat').textContent=tr('web.server_down');
    return setTimeout(poll,2000);}
  S.connected=!!st.connected;
  $('brestart').style.display=st.can_restart?'':'none';
  const linkbad = st.connected && st.link_ok===false;
  $('dot').className='dot'+(st.error?' err':
    (linkbad||st.warn?' warn':(st.connected?' on':'')));
  $('brelink').style.display=(st.connected&&(linkbad||st.fails>0))?'':'none';
  $('brelink').disabled=!!st.busy;
  const lw=$('linkwarn');
  if(st.warn||linkbad){
    const txt=st.warn||tr('web.link_lost');
    const extra=[];
    if(st.fails>0)extra.push(fmt('web.fails',{n:st.fails}));
    if(st.recoveries>0)extra.push(fmt('web.recoveries',{n:st.recoveries}));
    if(st.reconnects>0)extra.push(fmt('web.reconnects',{n:st.reconnects}));
    lw.className='banner alert';
    lw.innerHTML='<b>'+esc(tr('web.link_warning'))+'</b> &middot; '+esc(txt)+
      (extra.length?'<br><span class="small">'+esc(extra.join('  |  '))+
       '</span>':'');
    lw.style.display='';
  } else if(st.recoveries>0&&!st.busy){
    lw.className='banner info';
    lw.innerHTML='<b>'+esc(tr('web.info'))+'</b> &middot; '+
      esc(fmt('web.recovered_info',{n:st.recoveries,
        more:st.reconnects>0?fmt('web.reconnected_more',{n:st.reconnects}):''}));
    lw.style.display='';
  } else lw.style.display='none';
  $('idn').textContent=st.idn||tr('web.no_link');
  $('bconn').textContent=st.connected?tr('web.disconnect'):tr('web.connect');
  $('bonce').disabled=$('bcont').disabled=!st.connected||st.busy;
  $('bstop').disabled=!st.busy;
  mbFromState(st);
  $('bsweep').disabled=!st.connected||st.busy||!st.can_sweep;
  $('swnote').textContent=(st.connected&&!st.can_sweep)?
    tr('web.sweep_no_gen'):tr('web.sweep_note');
  const sw=st.sweep;
  $('swstat').textContent=sw&&sw.active?
    fmt('web.sweep_progress',{i:sw.i,n:sw.n}):'';
  if(sw&&sw.seq!==SW.seq){SW.seq=sw.seq;
    try{showSweep(await api('/api/sweep'));}catch(e){}}
  $('bfr').disabled=!st.connected||st.busy||!st.can_sweep;
  $('frnote').textContent=(st.connected&&!st.can_sweep)?
    tr('web.sweep_no_gen'):tr('web.fr_note');
  const fq=st.fresp;
  $('frstat').textContent=fq&&fq.active?
    fmt('web.fr_progress',{i:fq.i,n:fq.n}):'';
  if(fq&&fq.seq!==FR.seq){FR.seq=fq.seq;
    try{showFresp(await api('/api/fresp'));}catch(e){}}
  if(st.busy&&st.progress&&st.progress[1]>1){$('pg').style.display='';
    $('pg').max=st.progress[1];$('pg').value=st.progress[0];}
  else $('pg').style.display='none';
  $('stat').textContent=st.error?(tr('web.error')+': '+st.error):st.status;
  if(st.hardware)$('hwinfo').textContent=fmt('web.hw_info',
    {hardware:st.hardware,profile:st.profile,points:num(st.max_mem)});
  if(!S.demosLoaded&&st.demos){S.demosLoaded=true;fillDemos(st.demos);}
  demoNote(st);
  if(!S.cfgLoaded&&st.settings){S.cfgLoaded=true;applySettings(st);}
  if(st.seq!==S.seq&&st.seq>=0){S.seq=st.seq;
    try{show(await api('/api/result'));}catch(e){}}
  setTimeout(poll, st.busy?400:1200);}

(async()=>{ let st={};
  try{st=await api('/api/state');}catch(e){}
  fillLanguages(st.language||window.LANG||'en');
  $('win').innerHTML=(st.windows||['blackmanharris']).map(
    w=>'<option'+(w===(st.default_window||'')?' selected':'')+'>'+w+'</option>'
    ).join('');
  if(st.defaults){$('cycles').value=st.defaults.cycles;
    $('harm').value=st.defaults.harmonics;
    $('fit').checked=st.defaults.sinefit;}
  if(st.demos){fillDemos(st.demos);S.demosLoaded=true;}
  if(st.resource)$('res').value=st.resource;
  if(st.settings){applySettings(st);S.cfgLoaded=true;}
  poll();})();
</script></body></html>
"""
