# Dev Container 映像檔。
# 先建好要掛 volume 的目錄並交給 vscode 使用者：具名 volume 第一次建立時會沿用
# 映像檔中該目錄的擁有者，否則會是 root，延伸套件與 Claude Code 寫不進去。
FROM mcr.microsoft.com/devcontainers/python:1-3.11-bookworm

RUN mkdir -p /home/vscode/.vscode-server/extensions /home/vscode/.claude \
 && chown -R vscode:vscode /home/vscode/.vscode-server /home/vscode/.claude
