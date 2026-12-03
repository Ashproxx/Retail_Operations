from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ASSETS = Path(__file__).parent / 'static'

def mount_dashboard(api):
    api.mount('/dashboard-assets', StaticFiles(directory=ASSETS), name='dashboard-assets')

    @api.get('/dashboard', include_in_schema=False)
    def dashboard():
        from fastapi.responses import RedirectResponse
        return RedirectResponse('/models', status_code=307)
