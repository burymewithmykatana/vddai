from pydantic import BaseModel, Field


class ModelCatalogEntry(BaseModel):
    registry_model_version: str = Field(
        description="Approved registry version accepted by prediction admission."
    )
    model_family: str
    package_id: str
    dataset_category: str


class ModelCatalog(BaseModel):
    default_registry_version: str | None
    models: list[ModelCatalogEntry]
