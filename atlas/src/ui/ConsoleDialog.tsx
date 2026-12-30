import { useEffect, useId, useRef, type MouseEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { usePageActive } from '../app/pageActivity';

type ConsoleDialogProps = { title: string; busy?: boolean;
  /** Holds a form that is saved by its own button: a tap outside must not throw away what was typed. */
  keepEdits?: boolean; onClose: () => void; children: ReactNode };

/** A dialog of a kept page that is not on screen closes; it opens again when the page returns. */
export function ConsoleDialog(props: ConsoleDialogProps) {
  return usePageActive() ? <OpenConsoleDialog {...props} /> : null;
}

/** Native modal supplies focus trapping, background isolation and focus restoration. */
function OpenConsoleDialog({
  title,
  busy = false,
  keepEdits = false,
  onClose,
  children,
}: ConsoleDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const pressedOutside = useRef(false), edited = useRef(false);
  const outside = (event: MouseEvent<HTMLDialogElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    return event.target === event.currentTarget &&
      (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom);
  };
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return createPortal(
    <dialog
      ref={ref}
      className="parameter-dialog"
      aria-labelledby={titleId}
      onChange={() => { edited.current = true; }}
      onPointerDown={(event) => { pressedOutside.current = outside(event); }}
      onClick={(event) => {
        if (pressedOutside.current && outside(event) && !busy && !(keepEdits && edited.current)) onClose();
      }}
      onKeyDown={(event) => event.stopPropagation()}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <h2 id={titleId}>{title}</h2>
      {children}
    </dialog>,
    document.fullscreenElement ?? document.body,
  );
}
