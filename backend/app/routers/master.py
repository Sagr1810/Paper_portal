from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import List, Optional
from app.database import get_db
from app import models, schemas
from app.dependencies import get_current_user, get_owner, require_roles

router = APIRouter(prefix="/api/master", tags=["master-data"])


# ── Colleges ───────────────────────────────────────────────────────────────

@router.get("/colleges", response_model=List[schemas.CollegeOut])
def list_colleges(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    q = db.query(models.College).filter(models.College.is_active == True)
    if current_user.role != "owner":
        if not current_user.college_id:
            return []
        q = q.filter(models.College.id == current_user.college_id)
    return q.order_by(models.College.name).all()


@router.post("/colleges", response_model=schemas.CollegeOut, status_code=201)
def create_college(body: schemas.CollegeCreate, db: Session = Depends(get_db), _=Depends(get_owner)):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "College name is required")
    existing = db.query(models.College).filter(func.lower(models.College.name) == name.lower()).first()
    if existing:
        if existing.is_active:
            raise HTTPException(409, f"College '{existing.name}' already exists")
        existing.is_active = True  # bring a deactivated college back
        db.commit()
        db.refresh(existing)
        return existing
    college = models.College(name=name)
    db.add(college)
    db.commit()
    db.refresh(college)
    return college


@router.patch("/colleges/{college_id}", response_model=schemas.CollegeOut)
def update_college(college_id: int, body: schemas.CollegeUpdate, db: Session = Depends(get_db), _=Depends(get_owner)):
    college = db.query(models.College).filter(models.College.id == college_id).first()
    if not college:
        raise HTTPException(404, "College not found")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "College name is required")
        clash = db.query(models.College).filter(
            func.lower(models.College.name) == name.lower(),
            models.College.id != college_id,
        ).first()
        if clash:
            raise HTTPException(409, f"College '{clash.name}' already exists")
        college.name = name
    db.commit()
    db.refresh(college)
    return college


@router.delete("/colleges/{college_id}", status_code=204)
def delete_college(college_id: int, db: Session = Depends(get_db), _=Depends(get_owner)):
    college = db.query(models.College).filter(models.College.id == college_id).first()
    if not college:
        raise HTTPException(404, "College not found")
    if db.query(models.Department).filter(
        models.Department.college_id == college_id, models.Department.is_active == True
    ).count():
        raise HTTPException(400, "Deactivate this college's departments first")
    if db.query(models.User).filter(
        models.User.college_id == college_id, models.User.is_active == True
    ).count():
        raise HTTPException(400, "This college still has active users. Deactivate or move them first")
    college.is_active = False
    db.commit()


# ── Departments ────────────────────────────────────────────────────────────

@router.get("/departments", response_model=List[schemas.DepartmentOut])
def list_departments(
    college_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.Department).filter(models.Department.is_active == True)
    if current_user.role != "owner":
        # Everyone except the owner only sees their own college's departments
        if not current_user.college_id:
            return []
        q = q.filter(models.Department.college_id == current_user.college_id)
    elif college_id:
        q = q.filter(models.Department.college_id == college_id)
    return q.order_by(models.Department.name).all()


@router.post("/departments", response_model=schemas.DepartmentOut, status_code=201)
def create_department(body: schemas.DepartmentCreate, db: Session = Depends(get_db), _=Depends(get_owner)):
    college = db.query(models.College).filter(
        models.College.id == body.college_id, models.College.is_active == True
    ).first()
    if not college:
        raise HTTPException(404, "College not found. Create the college first")
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Department name is required")
    existing = db.query(models.Department).filter(
        models.Department.college_id == college.id,
        func.lower(models.Department.name) == name.lower(),
    ).first()
    if existing:
        if existing.is_active:
            raise HTTPException(409, f"Department '{existing.name}' already exists in {college.name}")
        existing.is_active = True
        existing.program_type = body.program_type
        db.commit()
        db.refresh(existing)
        return existing
    dept = models.Department(college_id=college.id, name=name, program_type=body.program_type)
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept


@router.delete("/departments/{dept_id}", status_code=204)
def delete_department(dept_id: int, db: Session = Depends(get_db), _=Depends(get_owner)):
    dept = db.query(models.Department).filter(models.Department.id == dept_id).first()
    if not dept:
        raise HTTPException(404, "Department not found")
    dept.is_active = False
    db.commit()


# ── Subjects ───────────────────────────────────────────────────────────────

def _faculty_subject_ids(db, user_id):
    from sqlalchemy import text as _t
    return [r[0] for r in db.execute(_t("SELECT subject_id FROM subject_faculty WHERE user_id = :u"), {"u": user_id})]


def _link_faculty(db, user_id, subject_id):
    from sqlalchemy import text as _t
    db.execute(_t("INSERT IGNORE INTO subject_faculty (subject_id, user_id) VALUES (:s, :u)"), {"s": subject_id, "u": user_id})


@router.get("/subjects", response_model=List[schemas.SubjectOut])
def list_subjects(
    department_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.Subject).filter(models.Subject.is_active == True)
    if current_user.role != "owner":
        if not current_user.college_id:
            return []
        q = q.join(models.Department, models.Subject.department_id == models.Department.id).filter(
            models.Department.college_id == current_user.college_id
        )
    if current_user.role == "faculty":
        q = q.filter(models.Subject.id.in_(_faculty_subject_ids(db, current_user.id) or [0]))
    if department_id:
        q = q.filter(models.Subject.department_id == department_id)
    return q.all()


@router.post("/subjects", response_model=schemas.SubjectOut, status_code=201)
def create_subject(
    body: schemas.SubjectCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_roles("owner", "faculty")),
):
    if current_user.role == "faculty":
        dept = db.query(models.Department).filter(models.Department.id == body.department_id).first()
        if not dept or dept.college_id != current_user.college_id:
            raise HTTPException(403, "You can only add subjects to departments of your own college")
    if current_user.role == "faculty":
        existing = db.query(models.Subject).filter(
            models.Subject.department_id == body.department_id,
            models.Subject.subject_code == body.subject_code,
        ).first()
        if existing:
            existing.is_active = True
            _link_faculty(db, current_user.id, existing.id)
            db.commit()
            db.refresh(existing)
            return existing
    subj = models.Subject(**body.model_dump())
    if current_user.role == "faculty":
        subj.created_by = current_user.id
    db.add(subj)
    db.commit()
    db.refresh(subj)
    if current_user.role == "faculty":
        _link_faculty(db, current_user.id, subj.id)
        db.commit()
    return subj


@router.patch("/subjects/{subject_id}", response_model=schemas.SubjectOut)
def update_subject(
    subject_id: int,
    body: schemas.SubjectUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_roles("owner", "faculty")),
):
    subj = db.query(models.Subject).filter(models.Subject.id == subject_id, models.Subject.is_active == True).first()
    if not subj:
        raise HTTPException(404, "Subject not found")
    if current_user.role == "faculty" and subject_id not in _faculty_subject_ids(db, current_user.id):
        raise HTTPException(403, "This subject is not in your list")
    if body.subject_code is not None:
        subj.subject_code = body.subject_code
    if body.subject_name is not None:
        subj.subject_name = body.subject_name
    if body.semester is not None:
        subj.semester = body.semester
    db.commit()
    db.refresh(subj)
    return subj


@router.delete("/subjects/{subject_id}", status_code=204)
def delete_subject(
    subject_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_roles("owner", "faculty")),
):
    subj = db.query(models.Subject).filter(models.Subject.id == subject_id).first()
    if not subj:
        raise HTTPException(404, "Subject not found")
    if current_user.role == "faculty":
        from sqlalchemy import text as _t
        if subject_id not in _faculty_subject_ids(db, current_user.id):
            raise HTTPException(403, "This subject is not in your list")
        db.execute(_t("DELETE FROM subject_faculty WHERE subject_id = :s AND user_id = :u"), {"s": subject_id, "u": current_user.id})
        left = db.execute(_t("SELECT COUNT(*) FROM subject_faculty WHERE subject_id = :s"), {"s": subject_id}).scalar()
        if not left:
            subj.is_active = False
    else:
        subj.is_active = False
    db.commit()


# ── Syllabus Units ─────────────────────────────────────────────────────────

@router.get("/units", response_model=List[schemas.UnitOut])
def list_units(
    subject_id: Optional[int] = None,
    db: Session = Depends(get_db),
    _=Depends(get_current_user),
):
    q = db.query(models.SyllabusUnit)
    if subject_id:
        q = q.filter(models.SyllabusUnit.subject_id == subject_id)
    return q.all()


@router.post("/units", response_model=schemas.UnitOut, status_code=201)
def create_unit(body: schemas.UnitCreate, db: Session = Depends(get_db), _=Depends(get_owner)):
    unit = models.SyllabusUnit(**body.model_dump())
    db.add(unit)
    db.commit()
    db.refresh(unit)
    return unit


# ── Course Outcomes ────────────────────────────────────────────────────────

@router.get("/cos", response_model=List[schemas.COOut])
def list_cos(
    subject_id: Optional[int] = None,
    db: Session = Depends(get_db),
    _=Depends(get_current_user),
):
    q = db.query(models.CourseOutcome)
    if subject_id:
        q = q.filter(models.CourseOutcome.subject_id == subject_id)
    return q.all()


@router.post("/cos", response_model=schemas.COOut, status_code=201)
def create_co(
    body: schemas.COCreate,
    db: Session = Depends(get_db),
    _=Depends(require_roles("owner", "faculty")),
):
    co = models.CourseOutcome(**body.model_dump())
    db.add(co)
    db.commit()
    db.refresh(co)
    return co


@router.patch("/cos/{co_id}", response_model=schemas.COOut)
def update_co(
    co_id: int,
    body: schemas.COUpdate,
    db: Session = Depends(get_db),
    _=Depends(require_roles("owner", "faculty")),
):
    co = db.query(models.CourseOutcome).filter(models.CourseOutcome.id == co_id).first()
    if not co:
        raise HTTPException(404, "CO not found")
    if body.co_code is not None:
        co.co_code = body.co_code
    if body.description is not None:
        co.description = body.description
    if body.po_mapping is not None:
        co.po_mapping = body.po_mapping
    db.commit()
    db.refresh(co)
    return co


@router.delete("/cos/{co_id}", status_code=204)
def delete_co(
    co_id: int,
    db: Session = Depends(get_db),
    _=Depends(require_roles("owner", "faculty")),
):
    co = db.query(models.CourseOutcome).filter(models.CourseOutcome.id == co_id).first()
    if not co:
        raise HTTPException(404, "CO not found")
    db.delete(co)
    db.commit()


# ── Bloom's Levels ─────────────────────────────────────────────────────────

@router.get("/blooms", response_model=List[schemas.BloomsOut])
def list_blooms(db: Session = Depends(get_db), _=Depends(get_current_user)):
    return db.query(models.BloomsLevel).order_by(models.BloomsLevel.order_num).all()


@router.post("/blooms", response_model=schemas.BloomsOut, status_code=201)
def create_blooms(body: schemas.BloomsCreate, db: Session = Depends(get_db), _=Depends(get_owner)):
    bl = models.BloomsLevel(**body.model_dump())
    db.add(bl)
    db.commit()
    db.refresh(bl)
    return bl


# ── Exam Configurations ────────────────────────────────────────────────────

@router.get("/exam-configs", response_model=List[schemas.ExamConfigOut])
def list_exam_configs(
    exam_type: Optional[str] = None,
    department_id: Optional[int] = None,
    program_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.ExamConfiguration).filter(models.ExamConfiguration.is_active == True)
    if current_user.role != "owner":  # college-only
        q = q.filter(models.ExamConfiguration.college_id == current_user.college_id)
    if exam_type:
        q = q.filter(models.ExamConfiguration.exam_type == exam_type)
    if department_id:
        q = q.filter(models.ExamConfiguration.department_id == department_id)
    return q.all()


@router.get("/exam-configs/{config_id}", response_model=schemas.ExamConfigOut)
def get_exam_config(
    config_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    config = db.query(models.ExamConfiguration).filter(
        models.ExamConfiguration.id == config_id,
        models.ExamConfiguration.is_active == True,
    ).first()
    if not config:
        raise HTTPException(404, "Exam configuration not found")
    if current_user.role != "owner" and config.college_id != current_user.college_id:
        raise HTTPException(404, "Exam configuration not found")
    return config


@router.post("/exam-configs", response_model=schemas.ExamConfigOut, status_code=201)
def create_exam_config(
    body: schemas.ExamConfigCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_owner),
):
    config = models.ExamConfiguration(
        exam_type=body.exam_type,
        department_id=body.department_id,
        subject_id=body.subject_id,
        name=body.name,
        total_marks=body.total_marks,
        duration_minutes=body.duration_minutes,
        instructions=body.instructions,
        sections_config=[s.model_dump() for s in body.sections_config],
        co_targets=body.co_targets,
        blooms_targets=body.blooms_targets,
        created_by=current_user.id,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


from fastapi import UploadFile as _UF, File as _File, Form as _Form


@router.post("/exam-configs/upload")
async def upload_exam_config(
    college_id: str = _Form(""),
    exam_type: str = _Form(...),
    name: str = _Form(""),
    duration_minutes: int = _Form(180),
    instructions: str = _Form(""),
    blooms: str = _Form(""),
    dry_run: bool = False,
    file: _UF = _File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_owner),
):
    """Owner uploads a college's mark-scheme CSV. dry_run only checks; otherwise saves the template."""
    import json as _json
    from app.csv_exam_parser import parse_exam_csv, build_sections_config
    errors, warnings = [], []

    if exam_type not in ("mid_semester", "remedial", "end_semester"):
        errors.append("Choose an exam type")

    college = None
    cid = None
    if college_id.strip():
        try:
            cid = int(college_id)
        except ValueError:
            cid = None
        college = db.query(models.College).filter(models.College.id == cid, models.College.is_active == True).first() if cid else None
        if not college:
            errors.append("College not found")

    from app.template_upload import standard_blooms
    bl = standard_blooms(exam_type)

    data = await file.read()
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(413, "The file is larger than 2 MB")
    sections, parsed_total = [], 0.0
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    try:
        parsed = parse_exam_csv(text)
        sections = build_sections_config(parsed)
        parsed_total = float(parsed.get("total_marks") or 0)
    except Exception as e:
        errors.append(f"The CSV could not be read as a mark-scheme: {e}")

    slots = [s for sec in sections for s in (sec.get("slots") or [])]
    if not slots and not any("could not be read" in e for e in errors):
        errors.append("No question slots were found in the file")
    total = round(sum(float(s.get("marks") or 0) for s in slots), 2)
    if slots and any(float(s.get("marks") or 0) <= 0 for s in slots):
        errors.append("Some slots have no marks")
    if parsed_total and slots and abs(parsed_total - total) > 0.01:
        warnings.append(f"The file's TOTAL row says {parsed_total:g} but its slots add up to {total:g}")

    if not dry_run and not errors:
        if not name.strip():
            errors.append("Enter a template name")
        else:
            dup = db.query(models.ExamConfiguration).filter(
                models.ExamConfiguration.name == name.strip(),
                models.ExamConfiguration.college_id == cid,
                models.ExamConfiguration.is_active == True,
            ).first()
            if dup:
                errors.append("A template with this name already exists for this college")

    summary = {
        "total_marks": total,
        "slots": len(slots),
        "sections": [{
            "name": sec.get("name"),
            "main_slots": len([s for s in (sec.get("slots") or []) if not s.get("is_or")]),
            "or_slots": len([s for s in (sec.get("slots") or []) if s.get("is_or")]),
            "marks": round(sum(float(s.get("marks") or 0) for s in (sec.get("slots") or [])), 2),
        } for sec in sections],
    }
    if dry_run or errors:
        if not dry_run:
            raise HTTPException(422, detail={"errors": errors, "warnings": warnings})
        return {"ok": not errors, "errors": errors, "warnings": warnings, "summary": summary}

    cfg = models.ExamConfiguration(
        exam_type=exam_type, name=name.strip(), total_marks=total,
        duration_minutes=duration_minutes, instructions=instructions.strip() or None,
        sections_config=sections, co_targets=None, blooms_targets=bl,
        college_id=cid, is_active=True, created_by=current_user.id,
    )
    db.add(cfg)
    db.commit()
    db.refresh(cfg)
    return {"ok": True, "id": cfg.id, "errors": [], "warnings": warnings, "summary": summary}


from typing import Optional as _Opt, List as _List
from pydantic import BaseModel as _BM


class _TemplateUpdate(_BM):
    name: _Opt[str] = None
    exam_type: _Opt[str] = None
    college_id: _Opt[int] = None
    all_colleges: bool = False
    duration_minutes: _Opt[int] = None
    instructions: _Opt[str] = None


class _BulkIds(_BM):
    ids: _List[int]


@router.post("/exam-configs/bulk-delete")
def bulk_delete_exam_configs(body: _BulkIds, db: Session = Depends(get_db),
                             current_user: models.User = Depends(get_owner)):
    rows = db.query(models.ExamConfiguration).filter(models.ExamConfiguration.id.in_(body.ids),
                                                     models.ExamConfiguration.is_active == True).all()
    for r in rows:
        r.is_active = False   # papers made from it keep working
    db.commit()
    return {"ok": True, "deleted": len(rows)}


@router.patch("/exam-configs/{config_id}")
def update_exam_config_details(config_id: int, body: _TemplateUpdate, db: Session = Depends(get_db),
                               current_user: models.User = Depends(get_owner)):
    cfg = db.query(models.ExamConfiguration).filter(models.ExamConfiguration.id == config_id,
                                                    models.ExamConfiguration.is_active == True).first()
    if not cfg:
        raise HTTPException(404, "Template not found")
    if body.exam_type is not None:
        if body.exam_type not in ("mid_semester", "remedial", "end_semester"):
            raise HTTPException(422, "Choose a valid exam type")
        cfg.exam_type = body.exam_type
    new_college = cfg.college_id
    if body.all_colleges:
        new_college = None
    elif body.college_id is not None:
        if not db.query(models.College).filter(models.College.id == body.college_id, models.College.is_active == True).first():
            raise HTTPException(404, "College not found")
        new_college = body.college_id
    new_name = body.name.strip() if body.name is not None else cfg.name
    if not new_name:
        raise HTTPException(422, "Enter a template name")
    dup = db.query(models.ExamConfiguration).filter(
        models.ExamConfiguration.name == new_name, models.ExamConfiguration.college_id == new_college,
        models.ExamConfiguration.is_active == True, models.ExamConfiguration.id != cfg.id).first()
    if dup:
        raise HTTPException(409, "A template with this name already exists for this college")
    cfg.name, cfg.college_id = new_name, new_college
    if body.duration_minutes is not None:
        cfg.duration_minutes = body.duration_minutes
    if body.instructions is not None:
        cfg.instructions = body.instructions.strip() or None
    db.commit()
    return {"ok": True, "id": cfg.id}


@router.delete("/exam-configs/{config_id}")
def delete_exam_config_one(config_id: int, db: Session = Depends(get_db),
                           current_user: models.User = Depends(get_owner)):
    cfg = db.query(models.ExamConfiguration).filter(models.ExamConfiguration.id == config_id,
                                                    models.ExamConfiguration.is_active == True).first()
    if not cfg:
        raise HTTPException(404, "Template not found")
    cfg.is_active = False
    db.commit()
    return {"ok": True}


@router.patch("/exam-configs/{config_id}/targets", response_model=schemas.ExamConfigOut)
def update_exam_config_targets(
    config_id: int,
    body: schemas.ExamConfigTargetsUpdate,
    db: Session = Depends(get_db),
    _=Depends(get_owner),
):
    """Update only the co_targets and blooms_targets of an existing exam configuration."""
    config = db.query(models.ExamConfiguration).filter(
        models.ExamConfiguration.id == config_id,
        models.ExamConfiguration.is_active == True,
    ).first()
    if not config:
        raise HTTPException(404, "Exam configuration not found")
    if body.co_targets is not None:
        config.co_targets = body.co_targets
    if body.blooms_targets is not None:
        config.blooms_targets = body.blooms_targets
    db.commit()
    db.refresh(config)
    return config
