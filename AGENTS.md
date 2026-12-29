After making any project changes, always run the complete test suite, Pylint, and Black's check mode:

```bash
python3 manage.py test
DJANGO_SETTINGS_MODULE=corvee.settings python3 -m pylint corvee
python3 -m black --check .
```
Use any available virtual environment. Install black and pylint if they are not already installed, using the versions used by the github actions workflow.
