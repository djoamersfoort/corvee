After making any project changes, always run the complete test suite, Pylint, and Black's check mode:

```bash
./venv/bin/python manage.py test
DJANGO_SETTINGS_MODULE=corvee.settings ./venv/bin/python -m pylint corvee
./venv/bin/python -m black --check .
```