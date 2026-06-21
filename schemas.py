from pydantic import BaseModel, Field
from datetime import datetime
from typing import Optional, List
from models import TransportMethod, ShipmentStatus, AlarmType, DisposalStatus, DisposalRole


class FruitCategoryCreate(BaseModel):
    name: str = Field(..., max_length=50)
    min_temp: float
    max_temp: float


class FruitCategoryOut(BaseModel):
    id: int
    name: str
    min_temp: float
    max_temp: float

    model_config = {"from_attributes": True}


class ShipmentCreate(BaseModel):
    batch_no: str = Field(..., max_length=50)
    transport_method: TransportMethod
    fruit_category_id: int
    origin: str = Field(..., max_length=100)
    destination: str = Field(..., max_length=100)
    preservation_methods: str = Field(..., max_length=200)


class TemperatureReadingIn(BaseModel):
    temperature: float


class TemperatureReadingOut(BaseModel):
    id: int
    shipment_id: int
    temperature: float
    recorded_at: datetime

    model_config = {"from_attributes": True}


class ChainBreakOut(BaseModel):
    id: int
    shipment_id: int
    temperature: float
    lower_bound: float
    upper_bound: float
    detected_at: datetime

    model_config = {"from_attributes": True}


class ShipmentOut(BaseModel):
    id: int
    batch_no: str
    transport_method: TransportMethod
    fruit_category_id: int
    fruit_category_name: str = ""
    origin: str
    destination: str
    preservation_methods: str
    status: ShipmentStatus
    created_at: datetime
    arrived_at: Optional[datetime] = None
    unloading_started_at: Optional[datetime] = None
    unloading_completed_at: Optional[datetime] = None
    transfer_started_at: Optional[datetime] = None
    dispatch_completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ShipmentMetrics(BaseModel):
    batch_no: str
    temperature_compliance_rate: float
    chain_break_count: int
    unloading_duration_minutes: Optional[float] = None
    waiting_transfer_duration_minutes: Optional[float] = None
    transfer_duration_minutes: Optional[float] = None
    total_operation_duration_minutes: Optional[float] = None


class DashboardItem(BaseModel):
    id: int
    batch_no: str
    transport_method: TransportMethod
    fruit_category_name: str
    origin: str
    destination: str
    preservation_methods: str
    status: ShipmentStatus
    latest_temperature: Optional[float] = None
    chain_break_count: int = 0
    created_at: datetime
    arrived_at: Optional[datetime] = None


class AlarmOut(BaseModel):
    id: int
    shipment_id: int
    alarm_type: AlarmType
    description: Optional[str] = None
    temperature: Optional[float] = None
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None
    chain_break_id: Optional[int] = None
    triggered_at: datetime
    resolved: str

    model_config = {"from_attributes": True}


class AlarmCreate(BaseModel):
    shipment_id: int
    alarm_type: AlarmType
    description: Optional[str] = None
    temperature: Optional[float] = None
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None


class ReviewRecordOut(BaseModel):
    id: int
    disposal_order_id: int
    reviewer: str
    review_result: str
    review_comment: Optional[str] = None
    reviewed_at: datetime

    model_config = {"from_attributes": True}


class ReviewRecordCreate(BaseModel):
    reviewer: str
    review_result: str
    review_comment: Optional[str] = None


class DisposalOrderOut(BaseModel):
    id: int
    alarm_id: int
    shipment_id: int
    order_no: str
    status: DisposalStatus
    assigned_role: Optional[DisposalRole] = None
    assignee: Optional[str] = None
    assigned_at: Optional[datetime] = None
    recheck_temperature: Optional[float] = None
    remedial_actions: Optional[str] = None
    affects_priority_dispatch: Optional[str] = None
    handled_at: Optional[datetime] = None
    handler: Optional[str] = None
    created_at: datetime
    closed_at: Optional[datetime] = None
    review_records: List[ReviewRecordOut] = []

    model_config = {"from_attributes": True}


class DisposalAssign(BaseModel):
    assigned_role: DisposalRole
    assignee: str


class DisposalHandle(BaseModel):
    recheck_temperature: Optional[float] = None
    remedial_actions: str
    affects_priority_dispatch: str
    handler: str


class ShipmentDetailOut(BaseModel):
    shipment: ShipmentOut
    alarms: List[AlarmOut]
    disposal_orders: List[DisposalOrderOut]


class AlarmStats(BaseModel):
    avg_close_hours: float
    total_closed: int
    total_open: int


class RepeatedAlarmItem(BaseModel):
    shipment_id: int
    batch_no: str
    alarm_count: int
    fruit_category_name: str


class StageStatsItem(BaseModel):
    stage_name: str
    completed_count: int
    avg_duration_minutes: Optional[float] = None
    on_time_count: int = 0
    on_time_rate: Optional[float] = None


class StageStatsResponse(BaseModel):
    unloading: StageStatsItem
    waiting_transfer: StageStatsItem
    transfer: StageStatsItem
    total_operation: StageStatsItem
