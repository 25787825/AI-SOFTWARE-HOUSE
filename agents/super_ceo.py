name: AI Software House - Daily Run

on:
  schedule:
    - cron: '0 4 * * *' # Every day at 9 AM Pakistan Time
  workflow_dispatch: # Allow manual run

jobs:
  daily-check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - name: Run Super CEO
        run: python main.py
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
