"""Two things ComfyUI doesn't do by itself: a live preview with every frame of a video, side by side, and reading pictures on the graphics chip of a Mac."""
import comfy.model_management
import comfy.sd
import folder_paths
import latent_preview
from comfy_execution.progress import get_progress_state


class StudioReaderLoader:
    """Like CLIPLoader, but always on the graphics chip. On a Mac, ComfyUI keeps text models on the processor, where answers take four times as long."""
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"name": (folder_paths.get_filename_list("text_encoders"),)}}

    RETURN_TYPES = ("CLIP",)
    FUNCTION = "load"
    CATEGORY = "studio"

    def load(self, name):
        path = folder_paths.get_full_path_or_raise("text_encoders", name)
        return (comfy.sd.load_clip([path], folder_paths.get_folder_paths("embeddings"), comfy.sd.CLIPType.STABLE_DIFFUSION, {"load_device": comfy.model_management.get_torch_device()}),)


NODE_CLASS_MAPPINGS = {"StudioReaderLoader": StudioReaderLoader}
_original = latent_preview.Latent2RGBPreviewer.decode_latent_to_preview_image


def _strip(self, preview_format, x0):
    if x0.ndim != 5 or x0.shape[2] < 2 or get_progress_state().client_id != "studio-app":
        return _original(self, preview_format, x0)
    b, c, t, h, w = x0[:1].shape
    strip = x0[:1].movedim(2, 3).reshape(b, c, 1, h, t * w)
    return ("JPEG", self.decode_latent_to_preview(strip), None)


latent_preview.Latent2RGBPreviewer.decode_latent_to_preview_image = _strip
