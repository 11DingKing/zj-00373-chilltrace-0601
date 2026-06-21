from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy import create_engine, func, desc
from sqlalchemy.orm import sessionmaker, Session
from datetime import datetime, timedelta
from typing import List, Optional
import uuid
import os

from models import (
    Base, FruitCategory, ColdChainShipment, TemperatureReading, ChainBreak,
    ShipmentStatus, Alarm, DisposalOrder, ReviewRecord, AlarmType, DisposalStatus, DisposalRole,
    DisconnectionPeriod,
)
from schemas import (
    FruitCategoryCreate, FruitCategoryOut,
    ShipmentCreate, ShipmentOut,
    TemperatureReadingIn, TemperatureReadingOut,
    ChainBreakOut, ShipmentMetrics, DashboardItem,
    AlarmOut, AlarmCreate,
    DisposalOrderOut, DisposalAssign, DisposalHandle,
    ReviewRecordOut, ReviewRecordCreate,
    ShipmentDetailOut, AlarmStats, RepeatedAlarmItem,
    StageStatsItem, StageStatsResponse,
    DisconnectionPeriodOut, TimelineEvent, TimelineEventType,
    RatingBreakdown, ShipmentMetricsV2, ShipmentDetailOutV2,
    DisconnectionStats,
)

DISCONNECTION_THRESHOLD_MINUTES = 15
DISCONNECTION_PENALTY_MULTIPLIER = 1.5
EXPECTED_SAMPLING_INTERVAL_MINUTES = 5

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
        transfer_started_at=s.transfer_started_at,
        dispatch_completed_at=s.dispatch_completed_at,
    )


def _generate_order_no() -> str:
    return f"CZ-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"


def _disposal_to_out(d: DisposalOrder) -> DisposalOrderOut:
    return DisposalOrderOut(
        id=d.id,
        alarm_id=d.alarm_id,
        shipment_id=d.shipment_id,
        order_no=d.order_no,
        status=d.status,
        assigned_role=d.assigned_role,
        assignee=d.assignee,
        assigned_at=d.assigned_at,
        recheck_temperature=d.recheck_temperature,
        remedial_actions=d.remedial_actions,
        affects_priority_dispatch=d.affects_priority_dispatch,
        handled_at=d.handled_at,
        handler=d.handler,
        created_at=d.created_at,
        closed_at=d.closed_at,
        review_records=[
            ReviewRecordOut(
                id=r.id,
                disposal_order_id=r.disposal_order_id,
                reviewer=r.reviewer,
                review_result=r.review_result,
                review_comment=r.review_comment,
                reviewed_at=r.reviewed_at,
            )
            for r in d.review_records
        ],
    )


def _create_disposal_for_alarm(db: Session, alarm: Alarm) -> DisposalOrder:
    order = DisposalOrder(
        alarm_id=alarm.id,
        shipment_id=alarm.shipment_id,
        order_no=_generate_order_no(),
        status=DisposalStatus.PENDING_ASSIGN,
    )
    db.add(order)
    db.flush()
    return order


def _check_and_create_disconnection(db: Session, shipment_id: int, new_reading_time: datetime) -> Optional[DisconnectionPeriod]:
    active_disconnection = (
        db.query(DisconnectionPeriod)
        .filter(
            DisconnectionPeriod.shipment_id == shipment_id,
            DisconnectionPeriod.is_active == 1,
        )
        .first()
    )

    if active_disconnection:
        return None

    last_reading = (
        db.query(TemperatureReading)
        .filter(TemperatureReading.shipment_id == shipment_id)
        .order_by(TemperatureReading.recorded_at.desc())
        .offset(1)
        .first()
    )

    if not last_reading:
        return None

    gap_minutes = (new_reading_time - last_reading.recorded_at).total_seconds() / 60

    if gap_minutes >= DISCONNECTION_THRESHOLD_MINUTES:
        disconnection = DisconnectionPeriod(
            shipment_id=shipment_id,
            disconnected_at=last_reading.recorded_at,
            last_check_at=new_reading_time,
        )
        db.add(disconnection)
        db.flush()

        alarm = Alarm(
            shipment_id=shipment_id,
            alarm_type=AlarmType.DEVICE_OFFLINE,
            description=f"设备断联：自 {last_reading.recorded_at.strftime('%Y-%m-%d %H:%M:%S')} 起无温度采样，断联时长约 {round(gap_minutes, 1)} 分钟",
            resolved="未处置",
        )
        db.add(alarm)
        db.flush()

        disconnection.alarm_id = alarm.id
        _create_disposal_for_alarm(db, alarm)

        return disconnection
    return None


def _resolve_disconnection(db: Session, shipment_id: int, reconnected_at: datetime) -> Optional[DisconnectionPeriod]:
    active_disconnection = (
        db.query(DisconnectionPeriod)
        .filter(
            DisconnectionPeriod.shipment_id == shipment_id,
            DisconnectionPeriod.is_active == 1,
        )
        .first()
    )

    if not active_disconnection:
        return None

    duration_minutes = (reconnected_at - active_disconnection.disconnected_at).total_seconds() / 60
    penalty_minutes = duration_minutes * DISCONNECTION_PENALTY_MULTIPLIER

    active_disconnection.reconnected_at = reconnected_at
    active_disconnection.duration_minutes = round(duration_minutes, 2)
    active_disconnection.penalty_minutes = round(penalty_minutes, 2)
    active_disconnection.is_active = 0
    active_disconnection.last_check_at = reconnected_at

    alarm = db.query(Alarm).filter(Alarm.id == active_disconnection.alarm_id).first()
    if alarm:
        alarm.description = (
            f"设备断联已恢复：断联时段 {active_disconnection.disconnected_at.strftime('%Y-%m-%d %H:%M:%S')} "
            f"至 {reconnected_at.strftime('%Y-%m-%d %H:%M:%S')}，"
            f"时长 {round(duration_minutes, 1)} 分钟，惩罚 {round(penalty_minutes, 1)} 分钟"
        )

    return active_disconnection


def _calculate_shipment_metrics(db: Session, shipment: ColdChainShipment) -> ShipmentMetricsV2:
    readings = shipment.temperature_readings
    disconnections = shipment.disconnection_periods
    chain_breaks = shipment.chain_breaks

    if not readings:
        return ShipmentMetricsV2(
            batch_no=shipment.batch_no,
            temperature_compliance_rate=0.0,
            chain_break_count=0,
            disconnection_count=0,
            total_disconnection_minutes=0.0,
            total_penalty_minutes=0.0,
            effective_sampling_count=0,
            compliant_sampling_count=0.0,
            temperature_break_count=0,
            rating_breakdown=RatingBreakdown(
                total_monitored_minutes=0.0,
                effective_sampling_minutes=0.0,
                compliant_sampling_minutes=0.0,
                temperature_break_minutes=0.0,
                disconnection_total_minutes=0.0,
                disconnection_penalty_minutes=0.0,
                compliant_rate_before_penalty=0.0,
                penalty_rate=0.0,
                final_compliant_rate=0.0,
                rating_level="无数据",
                rating_explanation="暂无温度采样数据",
            ),
        )

    cat = shipment.fruit_category
    min_temp = cat.min_temp if cat else 0
    max_temp = cat.max_temp if cat else 100

    temp_break_count = 0
    compliant_count = 0
    for r in readings:
        if min_temp <= r.temperature <= max_temp:
            compliant_count += 1
        else:
            temp_break_count += 1

    total_readings = len(readings)
    effective_sampling_minutes = total_readings * EXPECTED_SAMPLING_INTERVAL_MINUTES
    compliant_sampling_minutes = compliant_count * EXPECTED_SAMPLING_INTERVAL_MINUTES
    temperature_break_minutes = temp_break_count * EXPECTED_SAMPLING_INTERVAL_MINUTES

    total_disconnection_minutes = 0.0
    total_penalty_minutes = 0.0
    disconnection_count = 0

    for d in disconnections:
        if d.duration_minutes:
            total_disconnection_minutes += d.duration_minutes
            disconnection_count += 1
        if d.penalty_minutes:
            total_penalty_minutes += d.penalty_minutes

    active_disconnection = next((d for d in disconnections if d.is_active == 1), None)
    if active_disconnection:
        now = datetime.utcnow()
        current_duration = (now - active_disconnection.disconnected_at).total_seconds() / 60
        total_disconnection_minutes += current_duration
        total_penalty_minutes += current_duration * DISCONNECTION_PENALTY_MULTIPLIER
        disconnection_count += 1

    total_monitored_minutes = effective_sampling_minutes + total_disconnection_minutes
    compliant_rate_before_penalty = (
        round(compliant_sampling_minutes / effective_sampling_minutes * 100, 2)
        if effective_sampling_minutes > 0 else 0.0
    )

    penalty_rate = (
        round(total_penalty_minutes / total_monitored_minutes * 100, 2)
        if total_monitored_minutes > 0 else 0.0
    )

    final_compliant_minutes = compliant_sampling_minutes
    final_total_minutes = effective_sampling_minutes + total_penalty_minutes
    final_compliant_rate = (
        round(final_compliant_minutes / final_total_minutes * 100, 2)
        if final_total_minutes > 0 else 0.0
    )

    if final_compliant_rate >= 95:
        rating_level = "优秀"
    elif final_compliant_rate >= 85:
        rating_level = "良好"
    elif final_compliant_rate >= 70:
        rating_level = "合格"
    else:
        rating_level = "不合格"

    explanation_parts = []
    explanation_parts.append(f"有效采样 {total_readings} 次（{round(effective_sampling_minutes, 1)} 分钟）")
    explanation_parts.append(f"温度达标 {compliant_count} 次（{round(compliant_sampling_minutes, 1)} 分钟）")
    if temp_break_count > 0:
        explanation_parts.append(f"温度超标 {temp_break_count} 次（{round(temperature_break_minutes, 1)} 分钟）")
    if disconnection_count > 0:
        explanation_parts.append(f"设备断联 {disconnection_count} 次（{round(total_disconnection_minutes, 1)} 分钟，惩罚 {round(total_penalty_minutes, 1)} 分钟）")
    explanation_parts.append(f"惩罚前达标率 {compliant_rate_before_penalty}%，断联惩罚 {penalty_rate}%")
    explanation_parts.append(f"最终达标率 = 达标分钟 / (采样分钟 + 惩罚分钟) = {round(final_compliant_minutes, 1)} / {round(final_total_minutes, 1)} = {final_compliant_rate}%")
    rating_explanation = "；".join(explanation_parts)

    rating_breakdown = RatingBreakdown(
        total_monitored_minutes=round(total_monitored_minutes, 2),
        effective_sampling_minutes=round(effective_sampling_minutes, 2),
        compliant_sampling_minutes=round(compliant_sampling_minutes, 2),
        temperature_break_minutes=round(temperature_break_minutes, 2),
        disconnection_total_minutes=round(total_disconnection_minutes, 2),
        disconnection_penalty_minutes=round(total_penalty_minutes, 2),
        compliant_rate_before_penalty=compliant_rate_before_penalty,
        penalty_rate=penalty_rate,
        final_compliant_rate=final_compliant_rate,
        rating_level=rating_level,
        rating_explanation=rating_explanation,
    )

    unloading_duration = None
    if shipment.unloading_started_at and shipment.unloading_completed_at:
        delta = shipment.unloading_completed_at - shipment.unloading_started_at
        unloading_duration = round(delta.total_seconds() / 60, 1)

    waiting_transfer_duration = None
    if shipment.unloading_completed_at and shipment.transfer_started_at:
        delta = shipment.transfer_started_at - shipment.unloading_completed_at
        waiting_transfer_duration = round(delta.total_seconds() / 60, 1)

    transfer_duration = None
    if shipment.transfer_started_at and shipment.dispatch_completed_at:
        delta = shipment.dispatch_completed_at - shipment.transfer_started_at
        transfer_duration = round(delta.total_seconds() / 60, 1)

    total_operation_duration = None
    if shipment.arrived_at and shipment.dispatch_completed_at:
        delta = shipment.dispatch_completed_at - shipment.arrived_at
        total_operation_duration = round(delta.total_seconds() / 60, 1)

    return ShipmentMetricsV2(
        batch_no=shipment.batch_no,
        temperature_compliance_rate=round(final_compliant_rate, 1),
        chain_break_count=len(chain_breaks),
        disconnection_count=disconnection_count,
        total_disconnection_minutes=round(total_disconnection_minutes, 2),
        total_penalty_minutes=round(total_penalty_minutes, 2),
        effective_sampling_count=total_readings,
        compliant_sampling_count=compliant_count,
        temperature_break_count=temp_break_count,
        unloading_duration_minutes=unloading_duration,
        waiting_transfer_duration_minutes=waiting_transfer_duration,
        transfer_duration_minutes=transfer_duration,
        total_operation_duration_minutes=total_operation_duration,
        rating_breakdown=rating_breakdown,
    )


def _generate_timeline(db: Session, shipment: ColdChainShipment) -> List[TimelineEvent]:
    events = []
    event_id = 0

    cat = shipment.fruit_category
    min_temp = cat.min_temp if cat else 0
    max_temp = cat.max_temp if cat else 100

    stage_times = [
        ("到仓", shipment.arrived_at),
        ("开始卸车", shipment.unloading_started_at),
        ("完成卸车", shipment.unloading_completed_at),
        ("开始转运", shipment.transfer_started_at),
        ("完成分拨", shipment.dispatch_completed_at),
    ]
    for stage_name, stage_time in stage_times:
        if stage_time:
            event_id += 1
            events.append(TimelineEvent(
                id=f"stage_{event_id}",
                event_type=TimelineEventType.STAGE_CHANGE,
                timestamp=stage_time,
                title=f"阶段变更：{stage_name}",
                description=f"货批状态变更为「{stage_name}」",
                stage_name=stage_name,
                severity="info",
            ))

    for reading in shipment.temperature_readings:
        event_id += 1
        is_compliant = min_temp <= reading.temperature <= max_temp
        if is_compliant:
            events.append(TimelineEvent(
                id=f"temp_{event_id}",
                event_type=TimelineEventType.TEMPERATURE_READING,
                timestamp=reading.recorded_at,
                title=f"温度采样：{reading.temperature}℃",
                description=f"温度在正常范围内（{min_temp}~{max_temp}℃）",
                temperature=reading.temperature,
                lower_bound=min_temp,
                upper_bound=max_temp,
                is_compliant=True,
                severity="info",
            ))
        else:
            events.append(TimelineEvent(
                id=f"temp_{event_id}",
                event_type=TimelineEventType.TEMPERATURE_EXCEED,
                timestamp=reading.recorded_at,
                title=f"温度超标：{reading.temperature}℃",
                description=f"温度超出范围（{min_temp}~{max_temp}℃）",
                temperature=reading.temperature,
                lower_bound=min_temp,
                upper_bound=max_temp,
                is_compliant=False,
                severity="warning",
            ))

    for disconnection in shipment.disconnection_periods:
        event_id += 1
        events.append(TimelineEvent(
            id=f"disc_start_{event_id}",
            event_type=TimelineEventType.DISCONNECTION_START,
            timestamp=disconnection.disconnected_at,
            title="设备断联开始",
            description=("设备断联，无温度采样数据，此段时间将按1.5倍计入惩罚" +
                        (f"，惩罚 {disconnection.penalty_minutes} 分钟" if disconnection.penalty_minutes else "")),
            duration_minutes=disconnection.duration_minutes,
            penalty_minutes=disconnection.penalty_minutes,
            alarm_id=disconnection.alarm_id,
            severity="error",
        ))
        if disconnection.reconnected_at:
            event_id += 1
            events.append(TimelineEvent(
                id=f"disc_end_{event_id}",
                event_type=TimelineEventType.DISCONNECTION_END,
                timestamp=disconnection.reconnected_at,
                title="设备断联恢复",
                description=f"设备恢复连接，断联时长 {disconnection.duration_minutes} 分钟，惩罚 {disconnection.penalty_minutes} 分钟",
                duration_minutes=disconnection.duration_minutes,
                penalty_minutes=disconnection.penalty_minutes,
                alarm_id=disconnection.alarm_id,
                severity="success",
            ))

    for alarm in shipment.alarms:
        event_id += 1
        events.append(TimelineEvent(
            id=f"alarm_{event_id}",
            event_type=TimelineEventType.ALARM_TRIGGERED,
            timestamp=alarm.triggered_at,
            title=f"报警触发：{alarm.alarm_type.value}",
            description=alarm.description,
            alarm_id=alarm.id,
            temperature=alarm.temperature,
            lower_bound=alarm.lower_bound,
            upper_bound=alarm.upper_bound,
            severity="error" if alarm.alarm_type in [AlarmType.TEMPERATURE_EXCEED, AlarmType.DEVICE_OFFLINE] else "warning",
        ))

    for disposal in shipment.disposal_orders:
        event_id += 1
        events.append(TimelineEvent(
            id=f"disp_create_{event_id}",
            event_type=TimelineEventType.DISPOSAL_CREATED,
            timestamp=disposal.created_at,
            title=f"处置单创建：{disposal.order_no}",
            description=f"为报警创建处置单，状态：{disposal.status.value}",
            disposal_order_id=disposal.id,
            alarm_id=disposal.alarm_id,
            severity="warning",
        ))
        if disposal.assigned_at:
            event_id += 1
            events.append(TimelineEvent(
                id=f"disp_assign_{event_id}",
                event_type=TimelineEventType.DISPOSAL_ASSIGNED,
                timestamp=disposal.assigned_at,
                title=f"处置单已分派：{disposal.order_no}",
                description=f"分派给 {disposal.assigned_role.value} - {disposal.assignee}",
                disposal_order_id=disposal.id,
                severity="info",
            ))
        if disposal.handled_at:
            event_id += 1
            events.append(TimelineEvent(
                id=f"disp_handle_{event_id}",
                event_type=TimelineEventType.DISPOSAL_HANDLED,
                timestamp=disposal.handled_at,
                title=f"处置单已处理：{disposal.order_no}",
                description=disposal.remedial_actions or "已提交处置结果",
                disposal_order_id=disposal.id,
                temperature=disposal.recheck_temperature,
                severity="info",
            ))
        if disposal.closed_at:
            event_id += 1
            events.append(TimelineEvent(
                id=f"disp_review_{event_id}",
                event_type=TimelineEventType.DISPOSAL_REVIEWED,
                timestamp=disposal.closed_at,
                title=f"处置单已闭环：{disposal.order_no}",
                description="复核通过，处置单已闭环",
                disposal_order_id=disposal.id,
                severity="success",
            ))

    events.sort(key=lambda e: e.timestamp)
    return events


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

    now = datetime.utcnow()

    _check_and_create_disconnection(db, shipment_id, now)

    _resolve_disconnection(db, shipment_id, now)

    reading = TemperatureReading(shipment_id=shipment_id, temperature=data.temperature, recorded_at=now)
    db.add(reading)
    db.flush()

    cat = s.fruit_category
    if cat and (data.temperature < cat.min_temp or data.temperature > cat.max_temp):
        cb = ChainBreak(
            shipment_id=shipment_id,
            temperature=data.temperature,
            lower_bound=cat.min_temp,
            upper_bound=cat.max_temp,
            is_temperature_break=1,
        )
        db.add(cb)
        db.flush()

        alarm = Alarm(
            shipment_id=shipment_id,
            alarm_type=AlarmType.TEMPERATURE_EXCEED,
            description=f"温度超标：当前{data.temperature}℃，范围{cat.min_temp}~{cat.max_temp}℃",
            temperature=data.temperature,
            lower_bound=cat.min_temp,
            upper_bound=cat.max_temp,
            chain_break_id=cb.id,
            resolved="未处置",
        )
        db.add(alarm)
        db.flush()
        _create_disposal_for_alarm(db, alarm)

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


# ── 状态流转：到仓 → 卸车 → 待转运 → 转运 → 分拨 ────────

@app.post("/shipments/{shipment_id}/arrive", response_model=ShipmentOut)
def mark_arrived(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.IN_TRANSIT:
        raise HTTPException(400, f"当前状态为{s.status.value}，无法执行到仓操作")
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
    s.status = ShipmentStatus.WAITING_TRANSFER
    s.unloading_completed_at = datetime.utcnow()

    if s.unloading_started_at:
        unloading_duration = (s.unloading_completed_at - s.unloading_started_at).total_seconds() / 60
        if unloading_duration > 120:
            alarm = Alarm(
                shipment_id=shipment_id,
                alarm_type=AlarmType.UNLOADING_DELAY,
                description=f"卸车延误：用时{round(unloading_duration, 1)}分钟，超过阈值120分钟",
                resolved="未处置",
            )
            db.add(alarm)
            db.flush()
            _create_disposal_for_alarm(db, alarm)

    db.commit()
    db.refresh(s)
    return _shipment_to_out(s)


@app.post("/shipments/{shipment_id}/start-transfer", response_model=ShipmentOut)
def start_transfer(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.WAITING_TRANSFER:
        raise HTTPException(400, f"当前状态为{s.status.value}，无法开始转运")
    s.status = ShipmentStatus.TRANSFERRING
    s.transfer_started_at = datetime.utcnow()
    db.commit()
    db.refresh(s)
    return _shipment_to_out(s)


@app.post("/shipments/{shipment_id}/complete-dispatch", response_model=ShipmentOut)
def complete_dispatch(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    if s.status != ShipmentStatus.TRANSFERRING:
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

    metrics_v2 = _calculate_shipment_metrics(db, s)

    return ShipmentMetrics(
        batch_no=s.batch_no,
        temperature_compliance_rate=metrics_v2.temperature_compliance_rate,
        chain_break_count=metrics_v2.chain_break_count,
        unloading_duration_minutes=metrics_v2.unloading_duration_minutes,
        waiting_transfer_duration_minutes=metrics_v2.waiting_transfer_duration_minutes,
        transfer_duration_minutes=metrics_v2.transfer_duration_minutes,
        total_operation_duration_minutes=metrics_v2.total_operation_duration_minutes,
    )


@app.get("/shipments/{shipment_id}/metrics/v2", response_model=ShipmentMetricsV2)
def get_metrics_v2(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    return _calculate_shipment_metrics(db, s)


@app.get("/shipments/{shipment_id}/disconnections", response_model=List[DisconnectionPeriodOut])
def list_disconnections(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    return s.disconnection_periods


@app.get("/shipments/{shipment_id}/timeline", response_model=List[TimelineEvent])
def get_timeline(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    return _generate_timeline(db, s)


# ── 仪表盘 ────────────────────────────────────────────────

@app.get("/dashboard", response_model=List[DashboardItem])
def dashboard(db: Session = Depends(get_db)):
    shipments = (
        db.query(ColdChainShipment)
        .filter(ColdChainShipment.status != ShipmentStatus.DISPATCH_COMPLETE)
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


# ── 报警管理 ──────────────────────────────────────────────

@app.post("/alarms", response_model=AlarmOut)
def create_alarm(data: AlarmCreate, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == data.shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")
    alarm = Alarm(
        shipment_id=data.shipment_id,
        alarm_type=data.alarm_type,
        description=data.description,
        temperature=data.temperature,
        lower_bound=data.lower_bound,
        upper_bound=data.upper_bound,
        resolved="未处置",
    )
    db.add(alarm)
    db.flush()
    _create_disposal_for_alarm(db, alarm)
    db.commit()
    db.refresh(alarm)
    return alarm


@app.get("/alarms", response_model=List[AlarmOut])
def list_alarms(
    shipment_id: Optional[int] = Query(None),
    alarm_type: Optional[AlarmType] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(Alarm)
    if shipment_id:
        q = q.filter(Alarm.shipment_id == shipment_id)
    if alarm_type:
        q = q.filter(Alarm.alarm_type == alarm_type)
    return q.order_by(Alarm.triggered_at.desc()).all()


@app.get("/alarms/{alarm_id}", response_model=AlarmOut)
def get_alarm(alarm_id: int, db: Session = Depends(get_db)):
    alarm = db.query(Alarm).filter(Alarm.id == alarm_id).first()
    if not alarm:
        raise HTTPException(404, "报警不存在")
    return alarm


# ── 处置单管理 ────────────────────────────────────────────

@app.get("/disposal-orders", response_model=List[DisposalOrderOut])
def list_disposal_orders(
    status: Optional[DisposalStatus] = Query(None),
    shipment_id: Optional[int] = Query(None),
    assigned_role: Optional[DisposalRole] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(DisposalOrder)
    if status:
        q = q.filter(DisposalOrder.status == status)
    if shipment_id:
        q = q.filter(DisposalOrder.shipment_id == shipment_id)
    if assigned_role:
        q = q.filter(DisposalOrder.assigned_role == assigned_role)
    results = q.order_by(DisposalOrder.created_at.desc()).all()
    return [_disposal_to_out(d) for d in results]


@app.get("/disposal-orders/{order_id}", response_model=DisposalOrderOut)
def get_disposal_order(order_id: int, db: Session = Depends(get_db)):
    d = db.query(DisposalOrder).filter(DisposalOrder.id == order_id).first()
    if not d:
        raise HTTPException(404, "处置单不存在")
    return _disposal_to_out(d)


@app.post("/disposal-orders/{order_id}/assign", response_model=DisposalOrderOut)
def assign_disposal_order(order_id: int, data: DisposalAssign, db: Session = Depends(get_db)):
    d = db.query(DisposalOrder).filter(DisposalOrder.id == order_id).first()
    if not d:
        raise HTTPException(404, "处置单不存在")
    if d.status != DisposalStatus.PENDING_ASSIGN:
        raise HTTPException(400, f"当前状态为{d.status.value}，无法分派")
    d.assigned_role = data.assigned_role
    d.assignee = data.assignee
    d.assigned_at = datetime.utcnow()
    d.status = DisposalStatus.IN_PROGRESS
    db.commit()
    db.refresh(d)
    return _disposal_to_out(d)


@app.post("/disposal-orders/{order_id}/handle", response_model=DisposalOrderOut)
def handle_disposal_order(order_id: int, data: DisposalHandle, db: Session = Depends(get_db)):
    d = db.query(DisposalOrder).filter(DisposalOrder.id == order_id).first()
    if not d:
        raise HTTPException(404, "处置单不存在")
    if d.status != DisposalStatus.IN_PROGRESS:
        raise HTTPException(400, f"当前状态为{d.status.value}，无法提交处置")
    d.recheck_temperature = data.recheck_temperature
    d.remedial_actions = data.remedial_actions
    d.affects_priority_dispatch = data.affects_priority_dispatch
    d.handled_at = datetime.utcnow()
    d.handler = data.handler
    d.status = DisposalStatus.PENDING_REVIEW

    alarm = db.query(Alarm).filter(Alarm.id == d.alarm_id).first()
    if alarm:
        alarm.resolved = "待复核"

    db.commit()
    db.refresh(d)
    return _disposal_to_out(d)


@app.post("/disposal-orders/{order_id}/review", response_model=DisposalOrderOut)
def review_disposal_order(order_id: int, data: ReviewRecordCreate, db: Session = Depends(get_db)):
    d = db.query(DisposalOrder).filter(DisposalOrder.id == order_id).first()
    if not d:
        raise HTTPException(404, "处置单不存在")
    if d.status != DisposalStatus.PENDING_REVIEW:
        raise HTTPException(400, f"当前状态为{d.status.value}，无法复核")

    review = ReviewRecord(
        disposal_order_id=order_id,
        reviewer=data.reviewer,
        review_result=data.review_result,
        review_comment=data.review_comment,
    )
    db.add(review)

    if data.review_result == "通过":
        d.status = DisposalStatus.CLOSED
        d.closed_at = datetime.utcnow()
        alarm = db.query(Alarm).filter(Alarm.id == d.alarm_id).first()
        if alarm:
            alarm.resolved = "已闭环"
    elif data.review_result == "退回":
        d.status = DisposalStatus.IN_PROGRESS
        alarm = db.query(Alarm).filter(Alarm.id == d.alarm_id).first()
        if alarm:
            alarm.resolved = "处置中"

    db.commit()
    db.refresh(d)
    return _disposal_to_out(d)


# ── 货批详情（三段记录） ──────────────────────────────────

@app.get("/shipments/{shipment_id}/detail", response_model=ShipmentDetailOut)
def get_shipment_detail(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")

    alarms = db.query(Alarm).filter(Alarm.shipment_id == shipment_id).order_by(Alarm.triggered_at.desc()).all()
    disposal_orders = (
        db.query(DisposalOrder)
        .filter(DisposalOrder.shipment_id == shipment_id)
        .order_by(DisposalOrder.created_at.desc())
        .all()
    )

    return ShipmentDetailOut(
        shipment=_shipment_to_out(s),
        alarms=alarms,
        disposal_orders=[_disposal_to_out(d) for d in disposal_orders],
    )


@app.get("/shipments/{shipment_id}/detail/v2", response_model=ShipmentDetailOutV2)
def get_shipment_detail_v2(shipment_id: int, db: Session = Depends(get_db)):
    s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
    if not s:
        raise HTTPException(404, "货批不存在")

    alarms = db.query(Alarm).filter(Alarm.shipment_id == shipment_id).order_by(Alarm.triggered_at.desc()).all()
    disposal_orders = (
        db.query(DisposalOrder)
        .filter(DisposalOrder.shipment_id == shipment_id)
        .order_by(DisposalOrder.created_at.desc())
        .all()
    )
    disconnections = s.disconnection_periods
    metrics = _calculate_shipment_metrics(db, s)
    timeline = _generate_timeline(db, s)

    return ShipmentDetailOutV2(
        shipment=_shipment_to_out(s),
        alarms=alarms,
        disposal_orders=[_disposal_to_out(d) for d in disposal_orders],
        disconnection_periods=disconnections,
        metrics=metrics,
        timeline=timeline,
    )


@app.get("/stats/disconnections", response_model=DisconnectionStats)
def get_disconnection_stats(db: Session = Depends(get_db)):
    all_disconnections = db.query(DisconnectionPeriod).all()
    all_shipments = db.query(ColdChainShipment).all()

    total_disconnection_count = 0
    total_disconnection_minutes = 0.0
    total_penalty_minutes = 0.0
    shipments_with_disconnection = set()

    for d in all_disconnections:
        if d.duration_minutes:
            total_disconnection_count += 1
            total_disconnection_minutes += d.duration_minutes
            shipments_with_disconnection.add(d.shipment_id)
        if d.penalty_minutes:
            total_penalty_minutes += d.penalty_minutes

    active_disconnections = [d for d in all_disconnections if d.is_active == 1]
    now = datetime.utcnow()
    for d in active_disconnections:
        current_duration = (now - d.disconnected_at).total_seconds() / 60
        total_disconnection_minutes += current_duration
        total_penalty_minutes += current_duration * DISCONNECTION_PENALTY_MULTIPLIER
        total_disconnection_count += 1
        shipments_with_disconnection.add(d.shipment_id)

    avg_disconnection_minutes = (
        round(total_disconnection_minutes / total_disconnection_count, 2)
        if total_disconnection_count > 0 else 0.0
    )

    total_effective_minutes = 0.0
    total_compliant_minutes = 0.0
    for s in all_shipments:
        metrics = _calculate_shipment_metrics(db, s)
        total_effective_minutes += metrics.rating_breakdown.effective_sampling_minutes
        total_compliant_minutes += metrics.rating_breakdown.compliant_sampling_minutes

    overall_compliance_without_penalty = (
        round(total_compliant_minutes / total_effective_minutes * 100, 2)
        if total_effective_minutes > 0 else 0.0
    )

    overall_compliance_with_penalty = (
        round(total_compliant_minutes / (total_effective_minutes + total_penalty_minutes) * 100, 2)
        if (total_effective_minutes + total_penalty_minutes) > 0 else 0.0
    )

    impact_on_overall_compliance = round(
        overall_compliance_without_penalty - overall_compliance_with_penalty, 2
    )

    return DisconnectionStats(
        total_disconnection_count=total_disconnection_count,
        total_disconnection_minutes=round(total_disconnection_minutes, 2),
        total_penalty_minutes=round(total_penalty_minutes, 2),
        avg_disconnection_minutes=avg_disconnection_minutes,
        shipments_with_disconnection=len(shipments_with_disconnection),
        impact_on_overall_compliance=impact_on_overall_compliance,
    )


# ── 统计分析 ──────────────────────────────────────────────

@app.get("/stats/alarm-close-time", response_model=AlarmStats)
def get_alarm_close_stats(db: Session = Depends(get_db)):
    closed_orders = db.query(DisposalOrder).filter(
        DisposalOrder.status == DisposalStatus.CLOSED,
        DisposalOrder.closed_at.isnot(None),
    ).all()

    total_hours = 0.0
    count = 0
    for d in closed_orders:
        if d.created_at and d.closed_at:
            delta = d.closed_at - d.created_at
            total_hours += delta.total_seconds() / 3600
            count += 1

    avg_hours = round(total_hours / count, 2) if count > 0 else 0.0

    open_count = (
        db.query(DisposalOrder)
        .filter(DisposalOrder.status != DisposalStatus.CLOSED)
        .count()
    )

    return AlarmStats(
        avg_close_hours=avg_hours,
        total_closed=count,
        total_open=open_count,
    )


@app.get("/stats/repeated-alarms", response_model=List[RepeatedAlarmItem])
def get_repeated_alarms(limit: int = Query(10, ge=1, le=50), db: Session = Depends(get_db)):
    results = (
        db.query(
            Alarm.shipment_id,
            func.count(Alarm.id).label("alarm_count"),
        )
        .group_by(Alarm.shipment_id)
        .order_by(desc("alarm_count"))
        .limit(limit)
        .all()
    )

    items = []
    for shipment_id, alarm_count in results:
        if alarm_count < 1:
            continue
        s = db.query(ColdChainShipment).filter(ColdChainShipment.id == shipment_id).first()
        if s:
            items.append(RepeatedAlarmItem(
                shipment_id=s.id,
                batch_no=s.batch_no,
                alarm_count=alarm_count,
                fruit_category_name=s.fruit_category.name if s.fruit_category else "",
            ))
    return items


@app.get("/stats/stage-durations", response_model=StageStatsResponse)
def get_stage_duration_stats(db: Session = Depends(get_db)):
    UNLOADING_THRESHOLD = 120
    TRANSFER_THRESHOLD = 180
    TOTAL_THRESHOLD = 480

    shipments = db.query(ColdChainShipment).all()

    unloading_durations = []
    waiting_durations = []
    transfer_durations = []
    total_durations = []

    for s in shipments:
        if s.unloading_started_at and s.unloading_completed_at:
            dur = (s.unloading_completed_at - s.unloading_started_at).total_seconds() / 60
            unloading_durations.append(dur)
        if s.unloading_completed_at and s.transfer_started_at:
            dur = (s.transfer_started_at - s.unloading_completed_at).total_seconds() / 60
            waiting_durations.append(dur)
        if s.transfer_started_at and s.dispatch_completed_at:
            dur = (s.dispatch_completed_at - s.transfer_started_at).total_seconds() / 60
            transfer_durations.append(dur)
        if s.arrived_at and s.dispatch_completed_at:
            dur = (s.dispatch_completed_at - s.arrived_at).total_seconds() / 60
            total_durations.append(dur)

    def _calc(durations, threshold, name):
        count = len(durations)
        avg = round(sum(durations) / count, 1) if count > 0 else None
        on_time = sum(1 for d in durations if d <= threshold)
        rate = round(on_time / count * 100, 1) if count > 0 else None
        return StageStatsItem(
            stage_name=name,
            completed_count=count,
            avg_duration_minutes=avg,
            on_time_count=on_time,
            on_time_rate=rate,
        )

    return StageStatsResponse(
        unloading=_calc(unloading_durations, UNLOADING_THRESHOLD, "卸车"),
        waiting_transfer=_calc(waiting_durations, 9999, "待转运"),
        transfer=_calc(transfer_durations, TRANSFER_THRESHOLD, "转运"),
        total_operation=_calc(total_durations, TOTAL_THRESHOLD, "总作业"),
    )


# ── 前端页面 ──────────────────────────────────────────────

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    index_path = os.path.join(os.path.dirname(__file__), "static", "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"message": "东盟鲜果冷链温控追溯系统 API 已启动，请访问 /docs 查看接口文档"}
