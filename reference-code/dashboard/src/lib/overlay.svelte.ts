import type { Camera } from "./protocol";

/** What the overlay needs from Live: which previews core should send. */
export interface PreviewSource {
  showCameras(cameras: Camera[]): void;
}

/** The camera panel a status-bar chip opens: which camera it shows, or null when closed. Core sends previews only
 * while it is open (the Pi decodes nothing it hides). */
export class CameraOverlay {
  camera: Camera | null = $state(null);
  private source: PreviewSource;

  constructor(source: PreviewSource) {
    this.source = source;
  }

  get other(): Camera {
    return this.camera === "front" ? "side" : "front";
  }

  open(camera: Camera): void {
    this.camera = camera;
    this.source.showCameras([camera]);
  }

  toggle(): void {
    if (this.camera !== null) this.open(this.other);
  }

  close(): void {
    if (this.camera === null) return;
    this.camera = null;
    this.source.showCameras([]);
  }
}
