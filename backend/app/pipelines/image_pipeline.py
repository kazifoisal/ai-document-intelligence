"""Image & OCR pipeline: JPG/PNG/multi-frame TIFF, toggleable OpenCV steps, Tesseract OCR."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import numpy.typing as npt
import pytesseract
from PIL import Image, ImageSequence, UnidentifiedImageError

from app.core.config import Settings
from app.domain.enums import ExtractionMethod
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.repositories.inputs import PageCreate

ImageArray = npt.NDArray[np.uint8]
GrayImage = npt.NDArray[np.uint8]

_MIN_TEXT_PIXELS_FOR_DESKEW = 500
_MIN_SCALE_DELTA = 1.05


@dataclass(frozen=True, slots=True)
class PreprocessResult:
    """Output of OpenCV preprocessing plus the steps applied."""

    image: ImageArray
    steps_applied: tuple[str, ...]
    scale_factor: float
    deskew_angle: float


@dataclass(frozen=True, slots=True)
class OcrResult:
    """Recognised text and mean word confidence (0..1, ``None`` if no words were found)."""

    text: str
    confidence: float | None
    word_count: int
    deskew_angle: float
    steps_applied: tuple[str, ...] = ()
    scale_factor: float = 1.0


@dataclass(frozen=True, slots=True)
class ImagePageResult:
    """OCR result for a single image or TIFF frame."""

    page_number: int
    text: str
    ocr_confidence: float | None
    word_count: int
    deskew_angle: float
    scale_factor: float
    steps_applied: tuple[str, ...]

    def to_page_create(self) -> PageCreate:
        """Convert to the repository ``PageCreate`` input model."""
        return PageCreate(
            page_number=self.page_number,
            extracted_text=self.text,
            extraction_method=ExtractionMethod.OCR,
            ocr_confidence=self.ocr_confidence,
        )


def estimate_skew_angle(binary_inverted: GrayImage) -> float:
    """Estimate text skew in degrees from the min-area rectangle around ink pixels.

    Returns 0.0 when there is too little ink to estimate reliably.
    """
    ys, xs = np.nonzero(binary_inverted)
    if len(xs) < _MIN_TEXT_PIXELS_FOR_DESKEW:
        return 0.0
    points = np.column_stack((xs, ys)).astype(np.float32)
    angle = float(cv2.minAreaRect(points)[-1])
    if angle > 45:
        angle -= 90
    elif angle < -45:
        angle += 90
    return angle


def rotate(image: ImageArray, angle: float) -> ImageArray:
    """Rotate around the centre, filling uncovered corners with white."""
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    fill: int | tuple[int, int, int] = 255 if image.ndim == 2 else (255, 255, 255)
    rotated = cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=fill,
    )
    return np.asarray(rotated, dtype=np.uint8)


def _to_grayscale(image: ImageArray) -> GrayImage:
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        return np.asarray(cv2.cvtColor(image, cv2.COLOR_RGBA2GRAY), dtype=np.uint8)
    if image.shape[2] == 3:
        return np.asarray(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), dtype=np.uint8)
    return np.asarray(image[:, :, 0], dtype=np.uint8)


def _compute_upscale_factor(
    height: int, width: int, settings: Settings, source_dpi: float | None
) -> float:
    if not settings.ocr_upscale_enabled or width <= 0 or height <= 0:
        return 1.0
    scale = 1.0
    if source_dpi is not None and 0 < source_dpi < settings.ocr_min_dpi_for_upscale:
        scale = settings.ocr_target_dpi / source_dpi
    elif source_dpi is None and width < settings.ocr_upscale_min_width_px:
        scale = settings.ocr_upscale_min_width_px / width

    scale = min(scale, settings.ocr_upscale_max_factor)
    max_scale_by_pixels = float(np.sqrt(settings.image_max_pixels / float(height * width)))
    scale = min(scale, max_scale_by_pixels)
    return scale if scale > _MIN_SCALE_DELTA else 1.0


def preprocess_image(
    image: ImageArray,
    settings: Settings,
    *,
    source_dpi: float | None = None,
) -> PreprocessResult:
    """Apply toggleable OpenCV preprocessing steps configured via ``Settings``."""
    current = np.asarray(image, dtype=np.uint8)
    steps: list[str] = []

    if settings.ocr_grayscale_enabled and current.ndim == 3:
        current = _to_grayscale(current)
        steps.append("grayscale")

    height, width = current.shape[:2]
    scale = _compute_upscale_factor(height, width, settings, source_dpi)
    if scale > 1.0:
        new_w = max(1, int(round(width * scale)))
        new_h = max(1, int(round(height * scale)))
        current = np.asarray(
            cv2.resize(current, (new_w, new_h), interpolation=cv2.INTER_CUBIC),
            dtype=np.uint8,
        )
        steps.append("upscale")

    if settings.ocr_denoise_enabled:
        if current.ndim == 2:
            current = np.asarray(
                cv2.fastNlMeansDenoising(current, None, h=settings.ocr_denoise_strength),
                dtype=np.uint8,
            )
        else:
            current = np.asarray(
                cv2.fastNlMeansDenoisingColored(
                    current,
                    None,
                    h=settings.ocr_denoise_strength,
                    hColor=settings.ocr_denoise_strength,
                ),
                dtype=np.uint8,
            )
        steps.append("denoise")

    angle = 0.0
    if settings.ocr_deskew_enabled:
        gray_for_skew = _to_grayscale(current)
        _, binary_inv = cv2.threshold(
            gray_for_skew, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
        )
        estimated = estimate_skew_angle(np.asarray(binary_inv, dtype=np.uint8))
        if (
            settings.ocr_deskew_min_angle_degrees
            < abs(estimated)
            <= settings.ocr_deskew_max_angle_degrees
        ):
            angle = estimated
            current = rotate(current, angle)
            steps.append("deskew")

    if settings.ocr_adaptive_threshold_enabled:
        gray_for_thresh = _to_grayscale(current)
        current = np.asarray(
            cv2.adaptiveThreshold(
                gray_for_thresh,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY,
                settings.ocr_adaptive_block_size,
                settings.ocr_adaptive_c,
            ),
            dtype=np.uint8,
        )
        steps.append("adaptive_threshold")

    return PreprocessResult(
        image=current,
        steps_applied=tuple(steps),
        scale_factor=round(scale, 3),
        deskew_angle=round(angle, 3),
    )


class OcrEngine:
    """Stateless OCR engine configured from ``Settings``."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._config = f"--oem {settings.ocr_oem} --psm {settings.ocr_psm}"

    def preprocess_detailed(
        self, image: ImageArray, *, source_dpi: float | None = None
    ) -> PreprocessResult:
        """Run configured OpenCV preprocessing and return image + applied step metadata."""
        return preprocess_image(image, self._settings, source_dpi=source_dpi)

    def preprocess(
        self, gray: ImageArray, *, source_dpi: float | None = None
    ) -> tuple[ImageArray, float]:
        """Preprocess an image and return ``(processed_image, deskew_angle)``."""
        res = self.preprocess_detailed(gray, source_dpi=source_dpi)
        return res.image, res.deskew_angle

    def recognize(self, image: ImageArray, *, source_dpi: float | None = None) -> OcrResult:
        """Preprocess and OCR an image.

        Raises:
            DocumentProcessingError: ``ocr_failed`` if Tesseract is missing, times out, or errors.
        """
        prep = self.preprocess_detailed(image, source_dpi=source_dpi)
        try:
            data: dict[str, list[Any]] = pytesseract.image_to_data(
                prep.image,
                lang=self._settings.ocr_language,
                config=self._config,
                output_type=pytesseract.Output.DICT,
                timeout=self._settings.ocr_timeout_seconds,
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise DocumentProcessingError(
                ErrorCode.OCR_FAILED, "tesseract is not installed"
            ) from exc
        except RuntimeError as exc:
            raise DocumentProcessingError(
                ErrorCode.OCR_FAILED, f"tesseract timed out or failed: {type(exc).__name__}"
            ) from exc
        except pytesseract.TesseractError as exc:
            raise DocumentProcessingError(
                ErrorCode.OCR_FAILED, f"tesseract error (status {exc.status})"
            ) from exc
        return _assemble(
            data,
            angle=prep.deskew_angle,
            steps=prep.steps_applied,
            scale_factor=prep.scale_factor,
        )


def _assemble(
    data: dict[str, list[Any]],
    *,
    angle: float,
    steps: tuple[str, ...],
    scale_factor: float,
) -> OcrResult:
    """Rebuild line-structured text and mean confidence from ``image_to_data`` output."""
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    for i, word in enumerate(data["text"]):
        token = str(word).strip()
        conf = float(data["conf"][i])
        if not token or conf < 0:
            continue
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        lines.setdefault(key, []).append(token)
        confidences.append(conf)

    out: list[str] = []
    previous_par: tuple[int, int] | None = None
    for key in sorted(lines):
        par = key[:2]
        if previous_par is not None and par != previous_par:
            out.append("")
        out.append(" ".join(lines[key]))
        previous_par = par

    mean = (sum(confidences) / len(confidences) / 100.0) if confidences else None
    return OcrResult(
        text="\n".join(out),
        confidence=None if mean is None else round(min(max(mean, 0.0), 1.0), 4),
        word_count=len(confidences),
        deskew_angle=round(angle, 3),
        steps_applied=steps,
        scale_factor=scale_factor,
    )


def _extract_dpi(frame: Image.Image, parent: Image.Image) -> float | None:
    dpi_raw = frame.info.get("dpi") or parent.info.get("dpi")
    if isinstance(dpi_raw, tuple | list) and dpi_raw:
        try:
            x_dpi = float(dpi_raw[0])
            if 1.0 <= x_dpi <= 2400.0:
                return x_dpi
        except (TypeError, ValueError):
            return None
    return None


def count_frames(path: Path, settings: Settings) -> int:
    """Validate an image header and return its frame count without decoding all frames."""
    if not path.is_file():
        raise DocumentProcessingError(ErrorCode.FILE_MISSING, "image file not found")
    if path.stat().st_size == 0:
        raise DocumentProcessingError(ErrorCode.EMPTY_FILE, "image file is empty")

    Image.MAX_IMAGE_PIXELS = settings.image_max_pixels
    try:
        with Image.open(path) as img:
            if img.width * img.height > settings.image_max_pixels:
                raise DocumentProcessingError(
                    ErrorCode.IMAGE_TOO_LARGE,
                    f"image is {img.width}x{img.height}; "
                    f"IMAGE_MAX_PIXELS={settings.image_max_pixels}",
                )
            frames = int(getattr(img, "n_frames", 1))
    except Image.DecompressionBombError as exc:
        raise DocumentProcessingError(ErrorCode.IMAGE_TOO_LARGE, str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise DocumentProcessingError(
            ErrorCode.CORRUPTED_FILE, f"image could not be decoded ({type(exc).__name__})"
        ) from exc

    if frames > settings.max_pdf_pages:
        raise DocumentProcessingError(
            ErrorCode.PAGE_LIMIT_EXCEEDED,
            f"image has {frames} frames; MAX_PDF_PAGES={settings.max_pdf_pages}",
        )
    return frames


def iter_image_results(
    path: Path,
    settings: Settings,
    ocr: OcrEngine | None = None,
) -> Iterator[ImagePageResult]:
    """Process JPG, PNG, or multi-frame TIFF one frame at a time and yield OCR results."""
    count_frames(path, settings)
    engine = ocr or OcrEngine(settings)
    Image.MAX_IMAGE_PIXELS = settings.image_max_pixels
    try:
        with Image.open(path) as img:
            for index, frame in enumerate(ImageSequence.Iterator(img)):
                if frame.width * frame.height > settings.image_max_pixels:
                    raise DocumentProcessingError(
                        ErrorCode.IMAGE_TOO_LARGE,
                        f"frame {index + 1} is {frame.width}x{frame.height}; "
                        f"IMAGE_MAX_PIXELS={settings.image_max_pixels}",
                    )
                source_dpi = _extract_dpi(frame, img)
                converted = frame if frame.mode in ("L", "RGB") else frame.convert("RGB")
                arr = np.asarray(converted, dtype=np.uint8)
                result = engine.recognize(arr, source_dpi=source_dpi)
                del arr
                yield ImagePageResult(
                    page_number=index + 1,
                    text=result.text,
                    ocr_confidence=result.confidence,
                    word_count=result.word_count,
                    deskew_angle=result.deskew_angle,
                    scale_factor=result.scale_factor,
                    steps_applied=result.steps_applied,
                )
    except DocumentProcessingError:
        raise
    except Image.DecompressionBombError as exc:
        raise DocumentProcessingError(ErrorCode.IMAGE_TOO_LARGE, str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise DocumentProcessingError(
            ErrorCode.CORRUPTED_FILE, f"image could not be decoded ({type(exc).__name__})"
        ) from exc


def process_image(
    path: Path,
    settings: Settings,
    ocr: OcrEngine | None = None,
) -> list[ImagePageResult]:
    """Process all frames of an image file and return per-frame OCR results."""
    return list(iter_image_results(path, settings, ocr=ocr))


def iter_image_page_batches(
    path: Path,
    settings: Settings,
    ocr: OcrEngine | None = None,
) -> Iterator[list[PageCreate]]:
    """OCR each frame and yield ``PageCreate`` batches of ``PDF_PAGE_BATCH_SIZE``."""
    batch: list[PageCreate] = []
    for res in iter_image_results(path, settings, ocr=ocr):
        batch.append(res.to_page_create())
        if len(batch) >= settings.pdf_page_batch_size:
            yield batch
            batch = []
    if batch:
        yield batch
