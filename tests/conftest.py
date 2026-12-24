"""全部測試共用：FinMind 備援不可真的連到證交所／櫃買中心，也不可寫進真實快取。"""
import pytest

import company_filings
import datafeed
import official_feed


@pytest.fixture(autouse=True)
def _offline_fallback(monkeypatch, tmp_path):
    def blocked(url, data=None):
        raise RuntimeError(f'測試不可連網：{url}')
    monkeypatch.setattr(official_feed, '_get', blocked)
    monkeypatch.setattr(company_filings, '_http', blocked)
    monkeypatch.setattr(datafeed, 'PRICE_CACHE_DIR', tmp_path / 'price_cache')
