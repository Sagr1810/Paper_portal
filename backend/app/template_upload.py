"""Read a faculty member's own paper template (CSV / XLSX) and check it against the subject's syllabus."""
import csv
import io
import re

BLOOMS_NAMES = {"remember": "R", "understand": "U", "apply": "Ap", "analyze": "An",
                "analyse": "An", "evaluate": "E", "create": "C"}
SECTION_RE = re.compile(r"^(?:question|que|q)\s*\.?\s*\d+$", re.I)


class TemplateError(ValueError):
    pass


def _clean(v):
    return re.sub(r"\s+", " ", "" if v is None else str(v)).strip()


def _marks(v):
    s = _clean(v).lower()
    if s.endswith("m"):
        s = s[:-1].strip()
    try:
        return float(s)
    except ValueError:
        return None


def read_rows(filename, data):
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        ws = wb["Slot Assignments"] if "Slot Assignments" in wb.sheetnames else wb.worksheets[0]
        rows = [[_clean(c) for c in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    if name.endswith(".xls"):
        raise TemplateError("Old .xls files are not supported. Save the file as .xlsx or .csv and upload again.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    delim = "\t" if text.count("\t") > text.count(",") else ","
    return [[_clean(c) for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]


def _find_header(rows):
    for i, r in enumerate(rows[:40]):
        low = [c.lower() for c in r]
        slot_i = next((j for j, c in enumerate(low) if c in ("slot", "slot id", "slot label", "slot no", "slot_id")), None)
        marks_i = next((j for j, c in enumerate(low) if c in ("marks", "mark")), None)
        if slot_i is None or marks_i is None:
            continue
        cols = {
            "slot": slot_i,
            "marks": marks_i,
            "type": next((j for j, c in enumerate(low) if c == "type"), None),
            "co": next((j for j, c in enumerate(low) if c in ("co", "course outcome", "co code", "co_code")), None),
            "bloom": next((j for j, c in enumerate(low) if "bloom" in c), None),
            "text": next((j for j, c in enumerate(low) if c in ("question text", "question_text", "text", "question") and j != slot_i), None),
            "unit": next((j for j, c in enumerate(low) if c in ("unit", "unit code", "unit_code", "unit no")), None),
        }
        return i, cols
    return None, None


def parse_template(rows):
    h, cols = _find_header(rows)
    if h is None:
        raise TemplateError("Could not find the header row. The file needs columns named Slot and Marks "
                            "(and CO, Bloom's). Download the sample file to see the layout.")
    sections, cur = [], None
    for idx in range(h + 1, len(rows)):
        r = rows[idx]
        rownum = idx + 1

        def get(k):
            i = cols.get(k)
            return r[i] if i is not None and i < len(r) else ""

        label = get("slot")
        if not label or label.lower() in ("total", "grand total", "total marks"):
            continue
        raw_marks, typ, co = get("marks"), get("type").lower(), get("co")
        if not typ and not co and (SECTION_RE.match(label) or (raw_marks.lower().endswith("m") and re.search(r"\d", raw_marks))):
            cur = {"name": label, "stated": _marks(raw_marks), "slots": [], "row": rownum}
            sections.append(cur)
            continue
        if cur is None:
            m = re.match(r"^\s*(q\s*\.?\s*\d+)", label, re.I)
            cur = {"name": m.group(1) if m else "Section 1", "stated": None, "slots": [], "row": rownum}
            sections.append(cur)
        cur["slots"].append({
            "row": rownum, "label": label, "raw_marks": raw_marks, "marks": _marks(raw_marks),
            "is_or": bool(re.search(r"\bor\b|alt", typ)),
            "co": co, "bloom": get("bloom"), "text": get("text"), "unit": get("unit"),
        })
    return {"sections": [s for s in sections if s["slots"]], "has_unit": cols.get("unit") is not None}


def _norm_co(v):
    s = _clean(v)
    if not s:
        return ""
    m = re.fullmatch(r"(?i)(?:co)?[\s\-_.]*0*(\d+)", s)
    return f"CO{int(m.group(1))}" if m else s.upper()


def _norm_unit(v):
    s = _clean(v)
    if not s:
        return ""
    m = re.fullmatch(r"(?i)(?:unit|u)?[\s\-_.]*0*(\d+)", s)
    return f"U{int(m.group(1))}" if m else s.upper()


def validate_template(parsed, subject_cos, bloom_codes, units):
    """subject_cos: [co_code]; bloom_codes: [level_code]; units: {unit_code: weight_percent}."""
    errors, warnings, flat = [], [], []
    co_map = {_norm_co(c): c for c in subject_cos}
    bl_map = {c.lower(): c for c in bloom_codes}
    bl_map.update({k: v for k, v in BLOOMS_NAMES.items() if v in bloom_codes})
    unit_map = {_norm_unit(u): u for u in units}

    if not parsed["sections"]:
        errors.append("No question slots were found in the file.")
        return {"errors": errors, "warnings": warnings, "slots": [], "sections": [], "summary": None}
    if not co_map:
        errors.append("This subject has no Course Outcomes yet. Upload its syllabus PDF first (My Subjects), then try again.")

    seen = set()
    for si, sec in enumerate(parsed["sections"]):
        for s in sec["slots"]:
            row, label = s["row"], s["label"]
            if s["marks"] is None or s["marks"] <= 0:
                errors.append(f"Row {row}: marks for '{label}' is missing or not a positive number")
            key = (si, re.sub(r"\s+", "", label).lower(), s["is_or"])
            if key in seen:
                errors.append(f"Row {row}: slot '{label}' appears twice in {sec['name']}")
            seen.add(key)

            co = ""
            if s["co"]:
                nc = _norm_co(s["co"])
                if nc in co_map:
                    co = co_map[nc]
                elif co_map:
                    errors.append(f"Row {row}: '{s['co']}' is not a Course Outcome of this subject (it has {', '.join(sorted(co_map.values()))})")
            bl = ""
            if s["bloom"]:
                b = bl_map.get(_clean(s["bloom"]).lower())
                if b:
                    bl = b
                else:
                    errors.append(f"Row {row}: Bloom's level '{s['bloom']}' is not valid (use {', '.join(bloom_codes)})")
            un = ""
            if s["unit"]:
                nu = _norm_unit(s["unit"])
                if nu in unit_map:
                    un = unit_map[nu]
                else:
                    errors.append(f"Row {row}: '{s['unit']}' is not a unit of this subject's syllabus (it has {', '.join(sorted(unit_map.values()))})")
            txt = s["text"]
            if txt.lower() in ("none", "-", "—", "n/a"):
                txt = ""
            base = re.sub(r"[^A-Za-z0-9]", "", label) + ("_or" if s["is_or"] else "")
            flat.append({"sec": si, "row": row, "label": label, "slot_id": f"s{si + 1}_{base}",
                         "marks": s["marks"] or 0.0, "is_or": s["is_or"], "co": co, "bloom": bl,
                         "unit": un, "text": txt, "group": None})

    # pair every OR slot with the main slot of the same label in the same section
    mains = {(f["sec"], re.sub(r"\s+", "", f["label"]).lower()): f for f in flat if not f["is_or"]}
    for f in flat:
        if f["is_or"]:
            main = mains.get((f["sec"], re.sub(r"\s+", "", f["label"]).lower()))
            if not main:
                errors.append(f"Row {f['row']}: OR slot '{f['label']}' has no main slot with the same label in the same section")
            else:
                g = f"{main['slot_id']}_or"
                main["group"] = g
                f["group"] = g

    total = round(sum(f["marks"] for f in flat), 2)
    mand = round(sum(f["marks"] for f in flat if not f["is_or"]), 2)

    for si, sec in enumerate(parsed["sections"]):
        have = round(sum(f["marks"] for f in flat if f["sec"] == si and not f["is_or"]), 2)
        if sec["stated"] is not None and abs(sec["stated"] - have) > 0.01:
            warnings.append(f"{sec['name']}: the file says {sec['stated']:g}m but its main slots add up to {have:g}m")

    no_co = [f["label"] for f in flat if not f["co"]]
    no_bl = [f["label"] for f in flat if not f["bloom"]]
    if no_co:
        warnings.append(f"{len(no_co)} slot(s) have no CO ({', '.join(no_co[:6])}{'…' if len(no_co) > 6 else ''}). You can set them in the editor.")
    if no_bl:
        warnings.append(f"{len(no_bl)} slot(s) have no Bloom's level ({', '.join(no_bl[:6])}{'…' if len(no_bl) > 6 else ''}). You can set them in the editor.")
    unused = sorted(set(co_map.values()) - {f["co"] for f in flat if f["co"]})
    if unused and co_map:
        warnings.append(f"No slot uses {', '.join(unused)} of this subject.")

    if parsed["has_unit"] and units and mand > 0:
        by_unit = {}
        for f in flat:
            if f["unit"] and not f["is_or"]:
                by_unit[f["unit"]] = by_unit.get(f["unit"], 0) + f["marks"]
        for u, wp in sorted(units.items()):
            share = round(by_unit.get(u, 0) / mand * 100, 1)
            if abs(share - float(wp or 0)) > 10:
                warnings.append(f"{u}: {share}% of the marks, but the syllabus gives it {float(wp or 0):g}%")

    def dist(key):
        out = {}
        for f in flat:
            if f[key]:
                out[f[key]] = round(out.get(f[key], 0) + f["marks"], 2)
        return out

    summary = {"slots": len(flat), "sections": len(parsed["sections"]), "total_marks": total,
               "mandatory_marks": mand, "co_marks": dist("co"), "bloom_marks": dist("bloom")}
    return {"errors": errors, "warnings": warnings, "slots": flat, "sections": parsed["sections"], "summary": summary}


def targets_from(marks_by_code):
    tot = sum(marks_by_code.values())
    if tot <= 0:
        return None
    return {k: round(v / tot * 100, 2) for k, v in marks_by_code.items()}


# ---- layout of the sample_data mark-scheme files: Que, Mark, ..., MARKS, CO, BLOOM'S ----
def is_que_layout(rows):
    for r in rows[:40]:
        if r and r[0].strip().lower() == "que":
            return True
    return False


def parse_que_layout(rows):
    from app.csv_exam_parser import parse_exam_csv, _make_slot_label

    h = next(i for i, r in enumerate(rows[:40]) if r and r[0].strip().lower() == "que")
    qcol = next((j for j, c in enumerate(rows[h]) if "question" in c.lower()), 9)
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    text = buf.getvalue()
    try:
        parsed = parse_exam_csv(text)
    except (TypeError, AttributeError):
        parsed = parse_exam_csv(text.encode("utf-8"))
    except Exception as e:
        raise TemplateError(f"The mark-scheme file could not be read: {e}")

    # data rows in file order: not blank, not an OR marker, not the TOTAL line
    data = []
    for idx in range(h + 1, len(rows)):
        r = list(rows[idx]) + [""] * 12
        if r[6].strip().lower() == "total" or r[0].strip().lower().startswith("total"):
            continue
        if r[4].strip().upper() == "OR":
            continue
        if r[0].strip() or _marks(r[5]) is not None:
            data.append((idx + 1, r))

    flat = []
    for si, sec in enumerate(parsed["sections"]):
        m = re.match(r"^Q(\d+)$", sec["name"])
        qn = int(m.group(1)) if m else 0
        for q in sec["questions"]:
            flat.append((si, qn, q))
    if len(flat) != len(data):
        raise TemplateError(
            f"Could not match the file's rows to its question slots ({len(data)} rows, {len(flat)} slots). "
            "Please send this file to the administrator.")

    sections = []
    for si, sec in enumerate(parsed["sections"]):
        sections.append({"name": sec["name"], "stated": None, "slots": [], "row": 0})
    seen = [set() for _ in sections]
    for (si, qn, q), (rownum, r) in zip(flat, data):
        label = _make_slot_label(qn, q) if qn else (q.get("label") or "")
        key = (label, bool(q["is_or"]))
        if key in seen[si]:
            label = f"Q{qn} ({r[3].strip() or rownum})"
            if (label, bool(q["is_or"])) in seen[si]:
                label = f"{label} r{rownum}"
        seen[si].add((label, bool(q["is_or"])))
        marks = float(q["marks"] or 0)
        sections[si]["slots"].append({
            "row": rownum, "label": label, "raw_marks": f"{marks:g}", "marks": marks,
            "is_or": bool(q["is_or"]), "co": r[6].strip(), "bloom": r[7].strip(), "text": ("" if r[qcol].strip().startswith("←") else r[qcol].strip()), "unit": "",
        })
    return {"sections": [s for s in sections if s["slots"]], "has_unit": False}


def parse_any(filename, data):
    rows = read_rows(filename, data)
    if is_que_layout(rows):
        return parse_que_layout(rows)
    return parse_template(rows)


# ---- per-question checks: duplicates and Bloom's level vs the question's verbs ----
_LEVELS = ["R", "U", "Ap", "An", "E", "C"]
_LEVEL_NAMES = {"R": "Remember", "U": "Understand", "Ap": "Apply", "An": "Analyze", "E": "Evaluate", "C": "Create"}
_VERBS = {
    "R": "define identify list state recall recognize recognise name mention label enumerate select match",
    "U": "explain describe summarize summarise discuss classify interpret outline paraphrase elaborate illustrate infer restate translate exemplify",
    "Ap": "apply demonstrate execute implement use solve calculate compute determine trace simulate perform operate",
    "An": "analyze analyse compare contrast differentiate examine investigate categorize categorise distinguish derive deconstruct",
    "E": "evaluate justify critique assess defend validate judge argue recommend criticize criticise appraise",
    "C": "create design develop construct formulate generate devise compose plan build propose invent synthesize synthesise produce",
}
_VERB_LEVEL = {w: lv for lv, ws in _VERBS.items() for w in ws.split()}


def _verb_levels(text):
    found = {}
    for w in re.findall(r"[a-z]+", text.lower()):
        for cand in (w, w[:-1] if w.endswith("s") else w, w[:-2] if w.endswith("es") else w):
            if cand in _VERB_LEVEL:
                found.setdefault(_VERB_LEVEL[cand], cand)
                break
    return found


def check_questions(slots):
    import difflib
    flags, warnings = {}, []
    texts = [(s, _clean(s.get("text"))) for s in slots]
    with_text = [(s, t) for s, t in texts if t]
    if not with_text:
        return {"flags": flags, "warnings": warnings}

    def add(s, msg):
        flags.setdefault(id(s), []).append(msg)

    norm = [(s, t, " ".join(re.findall(r"[a-z0-9]+", t.lower()))) for s, t in with_text]
    for i in range(len(norm)):
        for j in range(i + 1, len(norm)):
            a, b = norm[i], norm[j]
            if len(a[2].split()) < 3 or len(b[2].split()) < 3:
                continue
            if difflib.SequenceMatcher(None, a[2], b[2]).ratio() >= 0.85:
                add(a[0], f"Same/similar as {b[0]['label']}")
                add(b[0], f"Same/similar as {a[0]['label']}")
                warnings.append(f"{a[0]['label']} and {b[0]['label']} have the same or very similar question")

    for s, t in with_text:
        lv = s.get("bloom")
        found = _verb_levels(t)
        if lv and found:
            top = max(found, key=lambda k: _LEVELS.index(k))
            if top != lv and lv in _LEVELS:
                msg = f"Looks like {_LEVEL_NAMES[top]} ('{found[top]}'), marked {_LEVEL_NAMES.get(lv, lv)}"
                add(s, msg)
                warnings.append(f"{s['label']}: {msg}")
        elif lv and not found:
            add(s, "No known action verb, Bloom's level not checked")

    missing = [s["label"] for s, t in texts if not t]
    if missing:
        warnings.append(f"{len(missing)} slot(s) have no question text ({', '.join(missing[:6])}{'…' if len(missing) > 6 else ''})")
    if len(warnings) > 14:
        extra = len(warnings) - 14
        warnings = warnings[:14] + [f"…and {extra} more question warnings (see the Check column in the slot table)"]
    return {"flags": flags, "warnings": warnings}

# ---- one standard Bloom's bell curve for every college ----
STANDARD_BLOOMS = {
    "end_semester": {"R": 10.0, "U": 15.0, "Ap": 30.0, "An": 25.0, "E": 15.0, "C": 5.0},
    "mid_semester": {"R": 15.0, "U": 20.0, "Ap": 30.0, "An": 20.0, "E": 10.0, "C": 5.0},
}
STANDARD_BLOOMS["remedial"] = STANDARD_BLOOMS["mid_semester"]


def standard_blooms(exam_type):
    return dict(STANDARD_BLOOMS.get(exam_type) or STANDARD_BLOOMS["mid_semester"])


# ---- does each question belong to the unit its CO / Unit column points to? ----
_UNIT_STOP = set("""the and for with using from that this into given based how what why when which are was were has have
 been can will not any all each its their there these those than then them they you your our out use used also
 define explain describe discuss apply analyze analyse compare evaluate create design develop list state identify
 write short note briefly example examples following question answer role concept concepts technique techniques
 method methods process steps step working work between about over under such other more most some may might""".split())


def _unit_tokens(text):
    out = set()
    for w in re.findall(r"[a-z][a-z0-9\-]+", (text or "").lower()):
        if len(w) < 3 or w in _UNIT_STOP:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 4 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def check_units(slots, unit_texts, unit_names):
    """unit_texts: {unit_code: text}; returns {"flags": {id(slot): [msg]}, "warnings": [..]}"""
    flags, warnings = {}, []
    if len(unit_texts) < 2:
        return {"flags": flags, "warnings": warnings}

    def num(c):
        m = re.search(r"(\d+)", str(c or ""))
        return int(m.group(1)) if m else None

    toks = {u: _unit_tokens(t) for u, t in unit_texts.items()}
    df = {}
    for ts in toks.values():
        for w in ts:
            df[w] = df.get(w, 0) + 1
    by_num = {num(u): u for u in unit_texts if num(u) is not None}
    unchecked = 0
    nomatch = []
    for s in slots:
        text = _clean(s.get("text"))
        if not text:
            continue
        exp = s.get("unit") if s.get("unit") in unit_texts else by_num.get(num(s.get("co")))
        if not exp:
            continue
        q = _unit_tokens(text)
        scores = {u: sum(1.0 / df[w] for w in (q & toks[u])) for u in unit_texts}
        best = max(scores, key=scores.get)
        if scores[best] < 1.0:
            unchecked += 1
            nomatch.append(s['label'])
            flags.setdefault(id(s), []).append('Not found in any unit topic of this subject')
            continue
        if scores[exp] >= scores[best]:
            continue
        nm = (unit_names.get(best) or "").rstrip(": ")
        msg = f"Looks like {best} ({nm}), expected {exp}"
        flags.setdefault(id(s), []).append(msg)
        src = s.get("co") or s.get("unit") or exp
        warnings.append(f"{s['label']}: marked {src} (belongs to {exp}), but the question looks like {best} ({nm})")
    if nomatch:
        warnings.insert(0, f"{len(nomatch)} question(s) do not match any unit topic of this subject ({', '.join(nomatch[:6])}{'…' if len(nomatch) > 6 else ''}). If this is most of the paper, it may belong to a different subject")
    return {"flags": flags, "warnings": warnings[:15]}
