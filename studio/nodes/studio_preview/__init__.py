"""Sends every frame of a video latent, side by side, as the live preview for renders started by the studio app."""
import latent_preview
from comfy_execution.progress import get_progress_state

NODE_CLASS_MAPPINGS = {}
_original = latent_preview.Latent2RGBPreviewer.decode_latent_to_preview_image


def _strip(self, preview_format, x0):
    if x0.ndim != 5 or x0.shape[2] < 2 or get_progress_state().client_id != "studio-app":
        return _original(self, preview_format, x0)
    b, c, t, h, w = x0[:1].shape
    strip = x0[:1].movedim(2, 3).reshape(b, c, 1, h, t * w)
    return ("JPEG", self.decode_latent_to_preview(strip), None)


latent_preview.Latent2RGBPreviewer.decode_latent_to_preview_image = _strip
