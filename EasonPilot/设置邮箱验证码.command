#!/bin/zsh
cd -- "${0:A:h}" || exit 1
if [[ ! -x .venv/bin/jobagent ]]; then
  print '找不到 EasonPilot 环境，请先在本目录运行 uv sync。'
  exit 1
fi
export JOBAGENT_HOME="$PWD"
exec .venv/bin/jobagent setup-codes
