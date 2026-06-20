from pydantic import BaseModel, Field
from datetime import datetime
from typing import Optional
from models import TransportMethod, ShipmentStatus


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
    dispatch_completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ShipmentMetrics(BaseModel):
    batch_no: str
    temperature_compliance_rate: float
    chain_break_count: int
    dispatch_duration_minutes: Optional[float] = None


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
