# Streamlit 網頁介面（app.py），本機檢視用。
# 映像檔只裝套件；程式與每日報告由 compose.yaml 掛載專案資料夾，
# git pull 拿到新報告後重新整理網頁即可，不必重建映像檔。
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
# ta==0.5.25（FinMind 依賴）在 setuptools>=68 下編譯失敗，與 CI 相同處理
RUN pip install --no-cache-dir "setuptools<68" \
 && pip install --no-cache-dir -r requirements.txt

EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]
