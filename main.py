from fastapi import FastAPI, Depends, HTTPException, Query
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from datetime import datetime, timedelta
from typing import List, Optional

from models import Base, FruitCategory, ColdChainShipment, TemperatureReading, ChainBreak, ShipmentStatus
from schemas import (
    FruitCategoryCreate, FruitCategoryOut,
    ShipmentCreate, ShipmentOut,
    TemperatureReadingIn, TemperatureReadingOut,
    ChainBreakOut, ShipmentMetrics, DashboardItem,
)

DATABASE_URL = "sqlite:///./chilltrace.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="东盟鲜果冷链温控追溯系统",
    description="管理东盟鲜果冷链运输的温控监测、断链报警和保鲜追溯",
    version="1.0.0",
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _shipment_to_out(s: ColdChainShipment) -> ShipmentOut:
    return ShipmentOut(
        id=s.id,
        batch_no=s.batch_no,
        transport_method=s.transport_method,
        fruit_category_id=s.fruit_category_id,
        fruit_category_name=s.fruit_category.name if s.fruit_category else "",
        origin=s.origin,
        destination=s.destination,
        preservation_methods=s.preservation_methods,
        status=s.status,
        created_at=s.created_at,
        arrived_at=s.arrived_at,
        unloading_started_at=s.unloading_started_at,
        unloading_completed_at=s.unloading_completed_at,
        dispatch_completed_at=s.dispatch_completed_at,
    )


# ── 水果品类 ──────────────────────────────────────────────

@app.post("/fruit-categories", response_model=FruitCategoryOut)
def create_fruit_category(data: FruitCategoryCreate, db: Session = Depends(get_db)):
    obj = FruitCategory(name=data.name, min_temp=data.min_temp, max_temp=data.max_temp)
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@app.get("/fruit-categories", response_model=List[FruitCategoryOut])
def list_fruit_categories(db: Session = Depends(get_db)):
    return db.query(FruitCategory).all()


# ── 冷链货批 ──────────────────────────────────────────────

@app.post("/shipments", response_model=ShipmentOut)
def create_shipment(data: ShipmentCreate, db: Session = Depends(get_db)):
    cat = db.query(FruitCategory).filter(FruitCategory.id == data.fruit_category_id).first()
    if not cat:
        raise HTTPException(404, "品类不存在")
    existing = db.query(ColdChainShipment).filter(ColdChainShipment.batch_no == data.batch_no).first()
    if existing:
        raise HTTPException(400, "批次号已存在")
    obj = ColdChainShipment(
        batch_no=data.batch_no,
        transport_method=data.transport_method,
        fruit_category_id=data.fruit_category_id,
        origin=data.origin,
        destination=data.destination,
        preservation_methods=data.preservation_methods,
    )
    db.add(obj)
    db.commit()
    db.refresh(obj)
    obj.fruit_category = cat
    return _shipment_to_out(obj)


@app.get("/shipments", response_model=List[ShipmentOut])
def list_shipments(status: Optional[ShipmentStatus] = Query(None), db: Session = Depends(get_db)):
    q = db.query(ColdChainShipment)
    if status:
        q = q.filter(ColdChainShipment.status == status)
    results = q.order_by(ColdChainShipment.created_at.desc()).all()
    return [_shipment_to_out(s) for s in results]


@app.get("/shipments/{shipment_id}", response_model=ShipmentOut)
def get_shipment(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    return _shipment_to_out(s)


# ── 温度采集 ──────────────────────────────────────────────

@app.post("/shipments/{shipment_id}/temperature", response_model=TemperatureReadingOut)
def record_temperature(shipment_id: int, data: TemperatureReadingIn, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")

    reading = TemperatureReading(shipment_id=shipment_id, temperature=data.temperature)
    db.add(reading)

    cat = s.fruit_category
    if cat and (data.temperature < cat.min_temp or data.temperature > cat.max_temp):
        cb = ChainBreak(
            shipment_id=shipment_id,
            temperature=data.temperature,
            lower_bound=cat.min_temp,
            upper_bound=cat.max_temp,
        )
        db.add(cb)

    db.commit()
    db.refresh(reading)
    return reading


@app.get("/shipments/{shipment_id}/temperatures", response_model=List[TemperatureReadingOut])
def list_temperatures(shipment_id: int, db: Session = Depends(get_db)):
    return db.query(TemperatureReading).filter(TemperatureReading.shipment_id == shipment_id).order_by(TemperatureReading.recorded_at).all()


# ── 断链记录 ──────────────────────────────────────────────

@app.get("/shipments/{shipment_id}/chain-breaks", response_model=List[ChainBreakOut])
def list_chain_breaks(shipment_id: int, db: Session = Depends(get_db)):
    return db.query(ChainBreak).filter(ChainBreak.shipment_id == shipment_id).order_by(ChainBreak.detected_at).all()


# ── 状态流转：到港 → 卸车 → 分拨 ─────────────────────────

@app.post("/shipments/{shipment_id}/arrive", response_model=ShipmentOut)
def mark_arrived(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.IN_TRANSIT:
        raise HTTPException(400, f"当前状态为{s.status.value}，无法执行到港操作")
    s.status = ShipmentStatus.ARRIVED
    s.arrived_at = datetime.utcnow()
    db.commit()
    db.refresh(s)
    return _shipment_to_out(s)


@app.post("/shipments/{shipment_id}/start-unloading", response_model=ShipmentOut)
def start_unloading(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.ARRIVED:
        raise HTTPException(400, f"当前状态为{s.status.value}，无法开始卸车")
    s.status = ShipmentStatus.UNLOADING
    s.unloading_started_at = datetime.utcnow()
    db.commit()
    db.refresh(s)
    return _shipment_to_out(s)


@app.post("/shipments/{shipment_id}/complete-unloading", response_model=ShipmentOut)
def complete_unloading(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.UNLOADING:
        raise HTTPException(400, f"当前状态为{s.status.value}，无法完成卸车")
    s.unloading_completed_at = datetime.utcnow()
    db.commit()
    db.refresh(s)
    return _shipment_to_out(s)


@app.post("/shipments/{shipment_id}/complete-dispatch", response_model=ShipmentOut)
def complete_dispatch(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.UNLOADING:
        raise HTTPException(400, f"当前状态为{s.status.value}，无法完成分拨")
    s.status = ShipmentStatus.DISPATCH_COMPLETE
    s.dispatch_completed_at = datetime.utcnow()
    db.commit()
    db.refresh(s)
    return _shipment_to_out(s)


# ── 指标统计 ──────────────────────────────────────────────

@app.get("/shipments/{shipment_id}/metrics", response_model=ShipmentMetrics)
def get_metrics(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")

    total_readings = db.query(TemperatureReading).filter(TemperatureReading.shipment_id == shipment_id).count()
    break_count = db.query(ChainBreak).filter(ChainBreak.shipment_id == shipment_id).count()

    compliance_rate = ((total_readings - break_count) / total_readings * 100) if total_readings > 0 else 100.0

    dispatch_duration = None
    if s.arrived_at and s.dispatch_completed_at:
        delta = s.dispatch_completed_at - s.arrived_at
        dispatch_duration = round(delta.total_seconds() / 60, 1)

    return ShipmentMetrics(
        batch_no=s.batch_no,
        temperature_compliance_rate=round(compliance_rate, 1),
        chain_break_count=break_count,
        dispatch_duration_minutes=dispatch_duration,
    )


# ── 仪表盘 ────────────────────────────────────────────────

@app.get("/dashboard", response_model=List[DashboardItem])
def dashboard(db: Session = Depends(get_db)):
    shipments = (
        db.query(ColdChainShipment)
        .filter(ColdChainShipment.status.in_([ShipmentStatus.IN_TRANSIT, ShipmentStatus.ARRIVED]))
        .order_by(ColdChainShipment.created_at.desc())
        .all()
    )
    items = []
    for s in shipments:
        latest_reading = (
            db.query(TemperatureReading)
            .filter(TemperatureReading.shipment_id == s.id)
            .order_by(TemperatureReading.recorded_at.desc())
            .first()
        )
        break_count = db.query(ChainBreak).filter(ChainBreak.shipment_id == s.id).count()
        items.append(DashboardItem(
            id=s.id,
            batch_no=s.batch_no,
            transport_method=s.transport_method,
            fruit_category_name=s.fruit_category.name if s.fruit_category else "",
            origin=s.origin,
            destination=s.destination,
            preservation_methods=s.preservation_methods,
            status=s.status,
            latest_temperature=latest_reading.temperature if latest_reading else None,
            chain_break_count=break_count,
            created_at=s.created_at,
            arrived_at=s.arrived_at,
        ))
    return items
