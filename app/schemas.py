from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


class ErrorResponse(BaseModel):
    error: dict


class MenuItemBase(BaseModel):
    name: str
    description: str | None = None
    isActive: bool = True


class FoodItem(MenuItemBase):
    id: str
    category: str | None = None
    price: float | None = None
    tags: list[str] = []
    imageUrl: str | None = None


class WineItem(MenuItemBase):
    id: str
    category: str | None = None
    region: str | None = None
    wineType: str | None = None
    grapes: str | None = None
    glassPrice: float | None = None
    bottlePrice: float | None = None
    imageUrl: str | None = None


class AdminFoodCreate(BaseModel):
    name: str
    description: str | None = None
    category: str | None = None
    price: float | None = None
    imageUrl: str | None = None


class AdminWineCreate(BaseModel):
    name: str
    description: str | None = None
    category: str | None = None
    region: str | None = None
    wineType: str | None = None
    grapes: str | None = None
    glassPrice: float | None = None
    bottlePrice: float | None = None
    imageUrl: str | None = None


class AdminFoodUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str | None = None
    description: str | None = None
    category: str | None = None
    price: float | None = None
    imageUrl: str | None = None
    isActive: bool | None = None


class MenuCategoryCreate(BaseModel):
    category: str
    subcategory: str | None = None
    orden: int = 0


class MenuCategoryItem(BaseModel):
    id: int
    category: str
    subcategory: str | None = None
    orden: int
    nameEs: str | None = None
    nameEn: str | None = None
    itemCount: int | None = None
    children: list["MenuCategoryItem"] = []


class AdminWineUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str | None = None
    description: str | None = None
    category: str | None = None
    region: str | None = None
    wineType: str | None = None
    grapes: str | None = None
    glassPrice: float | None = None
    bottlePrice: float | None = None
    imageUrl: str | None = None
    isActive: bool | None = None


class MenuResponse(BaseModel):
    id: str
    updatedAt: datetime
    currency: str = "EUR"
    food: list[FoodItem]
    wines: list[WineItem]


class ServiceWindowSchema(BaseModel):
    start: str
    end: str


class ScheduleDaySchema(BaseModel):
    date: str
    open: bool
    serviceWindows: list[ServiceWindowSchema] = []
    note: str | None = None


class ScheduleResponse(BaseModel):
    timezone: str = "Europe/Madrid"
    days: list[ScheduleDaySchema]


class AvailabilitySlot(BaseModel):
    time: str
    available: bool
    reason: str | None = None


class AvailabilityResponse(BaseModel):
    date: str
    partySize: int
    timezone: str = "Europe/Madrid"
    slots: list[AvailabilitySlot]


class AvailabilityRangeResponse(BaseModel):
    fromDate: str
    toDate: str
    partySize: int
    timezone: str = "Europe/Madrid"
    days: list[AvailabilityResponse]


class ReservationCustomer(BaseModel):
    name: str
    phone: str | None = None
    email: EmailStr | None = None


class ReservationCreate(BaseModel):
    date: str = Field(..., pattern=r"^(\d{2}-\d{2}-\d{4}|\d{4}-\d{2}-\d{2})$")
    time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    partySize: int = Field(..., ge=1, le=100)  # o máximo real vén das regras (CRM)
    customer: ReservationCustomer
    notes: str | None = None

    @field_validator("date")
    @classmethod
    def _normalize_date(cls, v: str) -> str:
        try:
            if len(v) == 10 and v[2] == "-" and v[5] == "-":
                dt = datetime.strptime(v, "%d-%m-%Y")
                return dt.strftime("%Y-%m-%d")
            dt = datetime.strptime(v, "%Y-%m-%d")
            return dt.strftime("%Y-%m-%d")
        except ValueError as e:
            raise ValueError("Invalid date format") from e


class ReservationAdminCreate(BaseModel):
    """Reserva creada desde o CRM (chamada de teléfono, mostrador...)."""
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str = Field(..., pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    partySize: int = Field(..., ge=1, le=200)
    customer: ReservationCustomer
    notes: str | None = None
    status: Literal["PENDING", "CONFIRMED"] = "CONFIRMED"
    # Se é True non se aplican os límites de reservas (slot cheo, persoas...): para casos excepcionais.
    ignoreLimits: bool = False
    sendEmail: bool = True


class ReservationOut(BaseModel):
    id: str
    status: Literal["PENDING", "CONFIRMED", "CANCELLED", "REJECTED"]
    date: str
    time: str
    partySize: int
    customer: ReservationCustomer
    notes: str | None = None
    createdAt: datetime


class CancelReservation(BaseModel):
    reason: str | None = None


class ContactProjectsCreate(BaseModel):
    name: str
    email: EmailStr
    phone: str | None = None
    company: str | None = None
    subject: str
    message: str
    consent: bool = False
    source: str | None = None
    proposalTitle: str | None = None
    proposalDiscipline: str | None = None
    proposalDescription: str | None = None
    proposalBio: str | None = None
    proposalSocials: str | None = None
    proposalHasFile: bool = False
    proposalFileBase64: str | None = None
    honeypot: str | None = None


class ContactProjectsOut(BaseModel):
    id: str
    status: Literal["RECEIVED"] = "RECEIVED"


class ProjectContactAdminItem(BaseModel):
    id: str
    name: str
    email: str
    phone: str | None = None
    company: str | None = None
    subject: str
    message: str
    consent: bool
    source: str | None = None
    proposalTitle: str | None = None
    proposalDiscipline: str | None = None
    proposalDescription: str | None = None
    proposalBio: str | None = None
    proposalSocials: str | None = None
    proposalHasFile: bool = False
    proposalFileBase64: str | None = None  # xa non se envía na lista: usa /contacts/projects/{id}/file
    isRead: bool = False
    readAt: datetime | None = None
    createdAt: datetime


class ProjectContactAdminListResponse(BaseModel):
    items: list[ProjectContactAdminItem]


class ProjectContactAdminStatsResponse(BaseModel):
    total: int
    unread: int


class EventBase(BaseModel):
    title: str
    dateStart: datetime
    dateEnd: datetime | None = None
    timezone: str = "Europe/Madrid"
    description: str
    category: str
    imageUrl: str
    locationName: str | None = None
    isPublished: bool = False


class EventPublicListItem(BaseModel):
    id: str
    title: str
    dateStart: datetime
    dateEnd: datetime | None = None
    timezone: str = "Europe/Madrid"
    description: str
    category: str
    locationName: str | None = None
    isPublished: bool = False


class EventPublicItem(EventBase):
    id: str


class EventPublicDetail(EventPublicItem):
    createdAt: datetime
    updatedAt: datetime


class EventPublicListResponse(BaseModel):
    items: list[EventPublicListItem]
    nextCursor: str | None = None


class EventAdminItem(EventPublicDetail):
    pass


class EventAdminListItem(BaseModel):
    id: str
    title: str
    dateStart: datetime
    dateEnd: datetime | None = None
    timezone: str = "Europe/Madrid"
    description: str
    category: str
    imageUrl: str | None = None
    locationName: str | None = None
    isPublished: bool = False
    createdAt: datetime
    updatedAt: datetime


class EventAdminListResponse(BaseModel):
    items: list[EventAdminListItem]
    nextCursor: str | None = None


class EventCreate(EventBase):
    pass


class EventUpdate(EventBase):
    pass


class EventCreateResponse(BaseModel):
    id: str


class CustomerOut(BaseModel):
    id: int
    name: str
    phone: str | None = None
    email: str | None = None
    reservationCount: int
    createdAt: datetime
    updatedAt: datetime


class ConfigItem(BaseModel):
    key: str
    value: str


class ConfigListResponse(BaseModel):
    items: list[ConfigItem]


class SiteStatusOut(BaseModel):
    maintenance: bool
    message: str | None = None
    adminPreview: bool = False


class SessionOut(BaseModel):
    authenticated: bool
    username: str | None = None


MenuCategoryItem.model_rebuild()


# --- Fotos / galería ---

class PhotoOut(BaseModel):
    id: int
    uid: str
    filename: str
    width: int
    height: int
    sizeBytes: int
    folderId: int | None = None
    isCover: bool = False
    coverOrder: int = 0
    isHidden: bool = False
    url: str
    thumbUrl: str
    createdAt: datetime


class PhotoFolderOut(BaseModel):
    id: int
    name: str
    position: int
    isPublic: bool
    isDefault: bool = False
    count: int = 0


class PhotoFolderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    isPublic: bool = True


class PhotoFolderUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str | None = Field(None, min_length=1, max_length=120)
    isPublic: bool | None = None
    isDefault: bool | None = None


class PhotoUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    filename: str | None = Field(None, min_length=1, max_length=255)
    # Distínguese "non enviado" de null (= mover a "sen carpeta") con model_fields_set.
    folderId: int | None = None
    isHidden: bool | None = None


class PhotosVisibility(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=500)
    hidden: bool


class PhotosMove(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=500)
    folderId: int | None = None


class PhotosDelete(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=500)


class CoversSet(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=50)


class PublicPhoto(BaseModel):
    id: str
    folderId: int | None = None
    width: int
    height: int
    url: str
    thumbUrl: str


class PublicFolder(BaseModel):
    id: int
    name: str
    count: int


class GalleryResponse(BaseModel):
    folders: list[PublicFolder]
    photos: list[PublicPhoto]
    # Carpeta que debe abrirse por defecto (None = todas as fotos).
    defaultFolderId: int | None = None


class EventCategoryOut(BaseModel):
    id: int
    name: str
    nameEs: str | None = None
    nameEn: str | None = None
    position: int
    eventCount: int = 0


class EventCategoryIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    nameEs: str | None = Field(None, max_length=100)
    nameEn: str | None = Field(None, max_length=100)


class EventCategoriesOrder(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=200)


class MenuCategoryUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    subcategory: str | None = Field(None, min_length=1, max_length=150)
    nameEs: str | None = Field(None, max_length=150)
    nameEn: str | None = Field(None, max_length=150)


class MenuCategoryOrder(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=300)


class NavItemOut(BaseModel):
    key: str
    visible: bool = True
    labelGl: str | None = None
    labelEs: str | None = None
    labelEn: str | None = None


class NavItemIn(BaseModel):
    key: str = Field(..., max_length=30)
    visible: bool = True
    labelGl: str | None = Field(None, max_length=60)
    labelEs: str | None = Field(None, max_length=60)
    labelEn: str | None = Field(None, max_length=60)


class NavUpdate(BaseModel):
    items: list[NavItemIn] = Field(..., min_length=1, max_length=30)
