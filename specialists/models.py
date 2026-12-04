import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

VehicleCategory = Literal["conventional", "electric"]
FuelType = Literal["petrol", "diesel"]


class CustomerVehicle(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    customer_name: str = Field(min_length=2, max_length=100)
    contact_number: str = Field(min_length=10, max_length=10)
    vehicle_category: VehicleCategory
    fuel_type: FuelType | None = None
    make: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=80)

    @field_validator("contact_number")
    @classmethod
    def validate_contact_number(cls, value: str) -> str:
        if re.fullmatch(r"\d{10}", value) is None:
            raise ValueError("contact number must contain exactly 10 digits")
        return value

    @model_validator(mode="after")
    def validate_fuel_category(self):
        if self.vehicle_category == "conventional" and self.fuel_type is None:
            raise ValueError("petrol or diesel fuel type is required")
        if self.vehicle_category == "electric" and self.fuel_type is not None:
            raise ValueError("fuel type must be omitted for electric vehicles")
        return self


class EnquirySubmission(CustomerVehicle):
    service_id: str = Field(min_length=1)


class BookingSubmission(CustomerVehicle):
    service_id: str = Field(min_length=1)
    slot_id: str = Field(min_length=1)


class ComplaintSubmission(CustomerVehicle):
    complaint_description: str = Field(min_length=5, max_length=2000)
    escalate_to_manager: bool = False


class IntentDecision(BaseModel):
    intent: Literal["faq", "service", "enquiry", "booking", "complaint"]
