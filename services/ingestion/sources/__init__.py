from services.ingestion.sources.ashby import AshbyAdapter
from services.ingestion.sources.base import BoardConfig, SourceAdapter
from services.ingestion.sources.greenhouse import GreenhouseAdapter
from services.ingestion.sources.lever import LeverAdapter
from services.ingestion.sources.remoteok import RemoteOKAdapter

ADAPTERS = {cls.name: cls for cls in (GreenhouseAdapter, LeverAdapter, AshbyAdapter, RemoteOKAdapter)}

__all__ = ['ADAPTERS', 'BoardConfig', 'SourceAdapter']
