"""Een bovengrens aan wat één verzoek aan bestanden mag sturen.

``DATA_UPLOAD_MAX_MEMORY_SIZE`` telt bestanden niet mee en gunicorn kent geen
grens aan de body. Zonder deze handler schrijft Django elke upload eerst
volledig naar schijf, ook van iemand die niet is ingelogd (de CSRF-controle
leest het formulier), en pas daarna kan een view zeggen dat het te groot is.

De grens ligt ruim boven wat de app zelf toestaat (tien foto's van 12 MB per
keer, ``festival/files.py``); de views houden hun eigen, strengere grenzen.
"""

from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, StopUpload


class QuotaUploadHandler(FileUploadHandler):
    def __init__(self, request=None):
        super().__init__(request)
        self.received = 0

    def receive_data_chunk(self, raw_data, start):
        # Tellen wat er werkelijk binnenkomt; de opgegeven lengte kan
        # ontbreken of onjuist zijn.
        self.received += len(raw_data)
        if self.received > settings.UPLOAD_MAX_TOTAL_BYTES:
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None
