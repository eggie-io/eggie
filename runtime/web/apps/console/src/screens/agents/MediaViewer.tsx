import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { Icon, cx } from "@eggie/ui";
import s from "./Agents.module.css";

// A slide opened large, as a native modal <dialog> like the kit's Modal.
export function MediaViewer({
  open,
  onClose,
  label,
  controls,
  children,
}: {
  open: boolean;
  onClose: () => void;
  label: string;
  controls?: ReactNode;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const pressed = useRef<EventTarget | null>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  // The dialog itself is the backdrop; the stage is the empty space around the slide.
  // A press that began on the slide (a video scrub dragged off it) or the second
  // click of the double-click that opened the viewer must not close it.
  const closeOutside = (event: MouseEvent) => {
    if (event.target === event.currentTarget && pressed.current === event.target && event.detail < 2) onClose();
  };

  return (
    <dialog
      ref={ref}
      className={s.viewer}
      aria-label={label}
      onClick={closeOutside}
      onPointerDown={(event) => { pressed.current = event.target; }}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      {open && (
        <>
          <div className={s.viewerStage} onClick={closeOutside}>{children}</div>
          {controls}
          <button type="button" className={s.viewerClose} aria-label="Close" onClick={onClose}>
            <Icon name="x" />
          </button>
        </>
      )}
    </dialog>
  );
}

// Fits the viewer first; a click goes to the picture's own pixels, around the point clicked.
export function ZoomImage({ src, alt }: { src: string; alt: string }) {
  const [full, setFull] = useState(false);
  const [grows, setGrows] = useState(false);
  const img = useRef<HTMLImageElement>(null);
  const point = useRef({ x: 0.5, y: 0.5 });

  // Full size only helps while the picture is drawn smaller than its own pixels.
  const measure = () => {
    const el = img.current;
    if (el) setGrows(el.naturalWidth > el.clientWidth + 1);
  };

  useEffect(() => {
    if (full) return;
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [full]);

  useLayoutEffect(() => {
    const stage = img.current?.closest(`.${s.viewerStage}`);
    if (!full || !stage) return;
    stage.scrollLeft = point.current.x * stage.scrollWidth - stage.clientWidth / 2;
    stage.scrollTop = point.current.y * stage.scrollHeight - stage.clientHeight / 2;
  }, [full]);

  const toggle = (event: MouseEvent) => {
    if (event.detail > 1 || (!full && !grows)) return;
    const box = event.currentTarget.getBoundingClientRect();
    // A keyboard press has no point: zoom on the middle.
    point.current = event.detail
      ? { x: (event.clientX - box.left) / box.width, y: (event.clientY - box.top) / box.height }
      : { x: 0.5, y: 0.5 };
    setFull(!full);
  };

  return (
    <button
      type="button"
      className={cx(s.viewerShot, full ? s.viewerFull : grows && s.viewerGrows)}
      aria-label={full ? "Fit to window" : "Show full size"}
      aria-disabled={!full && !grows}
      onClick={toggle}
    >
      <img ref={img} src={src} alt={alt} onLoad={measure} />
    </button>
  );
}
