import { useRef, useState, type KeyboardEvent, type SyntheticEvent } from "react";
import { Icon, cx } from "@eggie/ui";
import type { Media } from "../../agents/catalog";
import { MediaViewer, ZoomImage } from "./MediaViewer";
import s from "./Agents.module.css";

// One step's screenshots and videos. Keyed by the step, so it starts at the
// first slide whenever the step changes.
export function MediaSlider({ media, alt }: { media: Media[]; alt: string }) {
  const [index, setIndex] = useState(0);
  const [zoomed, setZoomed] = useState(false);
  // A video lives in the frame or in the viewer, never both: this carries its place across.
  const time = useRef(0);
  if (media.length === 0) return <div className={s.placeholder}>{alt}</div>;

  const many = media.length > 1;
  const item = media[index];
  const label = many ? `${alt} (${index + 1} of ${media.length})` : alt;
  const go = (next: number) => {
    time.current = 0;
    setIndex((next + media.length) % media.length);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "ArrowLeft") go(index - 1);
    else if (event.key === "ArrowRight") go(index + 1);
    else return;
    event.preventDefault();
  };

  const video = (className: string) => (
    // Keyed so moving between two videos loads the new file.
    <video
      key={item.src}
      className={className}
      src={item.src}
      aria-label={label}
      autoPlay
      loop
      muted
      playsInline
      controls
      onLoadedMetadata={(event: SyntheticEvent<HTMLVideoElement>) => { event.currentTarget.currentTime = time.current; }}
      onTimeUpdate={(event: SyntheticEvent<HTMLVideoElement>) => { time.current = event.currentTarget.currentTime; }}
    />
  );
  const controls = many && (
    <>
      <button type="button" className={cx(s.slideArrow, s.slidePrev)} aria-label="Previous screenshot" onClick={() => go(index - 1)}>
        <Icon name="chevron-left" />
      </button>
      <button type="button" className={cx(s.slideArrow, s.slideNext)} aria-label="Next screenshot" onClick={() => go(index + 1)}>
        <Icon name="chevron-right" />
      </button>
      <div className={s.slideDots}>
        {media.map((dot, n) => (
          <button
            key={dot.src}
            type="button"
            className={cx(s.slideDot, n === index && s.slideDotOn)}
            aria-label={`Show ${n + 1} of ${media.length}`}
            aria-current={n === index ? "true" : undefined}
            onClick={() => go(n)}
          />
        ))}
      </div>
    </>
  );

  // The viewer sits inside the slider, so the arrow keys move its slides too.
  return (
    <div className={s.slider} role={many ? "group" : undefined} aria-roledescription={many ? "slider" : undefined} onKeyDown={many ? onKeyDown : undefined}>
      {item.kind === "video" ? (
        !zoomed && video(s.shot)
      ) : (
        <img key={item.src} className={cx(s.shot, s.shotZoom)} src={item.src} alt={label} onClick={() => setZoomed(true)} />
      )}
      <button type="button" className={s.enlarge} aria-label="Enlarge" title="Enlarge" onClick={() => setZoomed(true)}>
        <Icon name="maximize" />
      </button>
      {controls}
      <MediaViewer open={zoomed} onClose={() => setZoomed(false)} label={label} controls={controls}>
        {item.kind === "video" ? video(s.viewerVideo) : <ZoomImage key={item.src} src={item.src} alt={label} />}
      </MediaViewer>
    </div>
  );
}
