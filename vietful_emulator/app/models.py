"""DTOs mirroring docs/vietful-openapi.json (Products tag subset)."""
from pydantic import BaseModel, Field


class CategoryItem(BaseModel):
    categoryCode: str | None = None
    categoryName: str | None = None


class UnitBriefItem(BaseModel):
    unitCode: str | None = None
    unitName: str | None = None
    length: float | None = None
    width: float | None = None
    height: float | None = None
    weight: float | None = None
    costPrice: float | None = None
    sellingPrice: float | None = None


class ProductDto(BaseModel):
    """Item of GET /api/v1/Products."""
    productId: int
    sku: str | None = None
    partnerSKU: str | None = None
    productName: str | None = None
    assetType: str | None = None
    hasSerial: bool = False
    hasExpiration: bool = False
    color: str | None = None
    size: str | None = None
    description: str | None = None
    isActive: bool = True
    units: list[str] | None = None
    categories: list[CategoryItem] | None = None


class ProductRecord(BaseModel):
    """Internal full record (superset). Detail and list views are projections of it."""
    productId: int
    sku: str
    partnerSKU: str
    productName: str
    assetType: str | None = None
    hasSerial: bool = False
    isExpiryDate: bool = False
    color: str | None = None
    size: str | None = None
    description: str | None = None
    isActive: bool = True
    outboundType: str | None = "FIFO"
    isLotNumber: bool = False
    isPhysical: bool = True
    packingNote: str | None = None
    avatarURL: str | None = None
    hsCode: str | None = None
    countryOfOrigin: str | None = None
    refCode: str | None = None
    units: list[UnitBriefItem] = Field(default_factory=list)
    categories: list[CategoryItem] = Field(default_factory=list)

    def to_list_dto(self) -> ProductDto:
        return ProductDto(
            productId=self.productId, sku=self.sku, partnerSKU=self.partnerSKU,
            productName=self.productName, assetType=self.assetType, hasSerial=self.hasSerial,
            hasExpiration=self.isExpiryDate, color=self.color, size=self.size,
            description=self.description, isActive=self.isActive,
            units=[u.unitCode for u in self.units if u.unitCode],
            categories=self.categories,
        )

    def to_detail_dto(self) -> dict:
        d = self.model_dump()
        d.update(isTrackingSerial=self.hasSerial, hasSerial=self.hasSerial, isAttribute=False,
                 isDiscreet=False, parentPartnerSKU=None, numDaysWarningExpDate=None,
                 numDaysExportBeforeExpDate=None, productBundles=[],
                 productBarcodes=[{"productId": self.productId, "productName": self.productName,
                                   "sku": self.sku, "partnerSKU": self.partnerSKU}])
        return d


class CreateProductDto(BaseModel):
    """Subset of CreateProductDto we accept."""
    sku: str
    partnerSKU: str
    productName: str
    unitCode: str | None = None
    unitName: str | None = None
    assetType: str | None = None
    color: str | None = None
    size: str | None = None
    description: str | None = None
    isExpiryDate: bool = False
    isTrackingSerial: bool = False
    categories: list[CategoryItem] | None = None


class UpdateProductDto(BaseModel):
    """Subset of UpdateProductDto we accept (all optional = partial update)."""
    productName: str | None = None
    assetType: str | None = None
    color: str | None = None
    size: str | None = None
    description: str | None = None
    isExpiryDate: bool | None = None
    isTrackingSerial: bool | None = None
    packingNote: str | None = None
    categories: list[CategoryItem] | None = None


class CreateProductResponseDto(BaseModel):
    productId: int
    sku: str
    partnerSKU: str


class WebhookSubscriberDto(BaseModel):
    endpoint: str = Field(min_length=1)


class ErrorModel(BaseModel):
    code: str | None = None
    errorMessage: str | None = None
