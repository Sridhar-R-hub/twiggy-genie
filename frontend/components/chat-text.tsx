import { Fragment } from "react";

// Render only inline bold. All other model content remains escaped React text;
// never parse arbitrary HTML, links, images or executable markup.
export function ChatText({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\*\*[^*\r\n]+\*\*)/g).map((part, index) =>
        /^\*\*[^*\r\n]+\*\*$/.test(part)
          ? <strong key={index}>{part.slice(2, -2)}</strong>
          : <Fragment key={index}>{part}</Fragment>
      )}
    </>
  );
}
