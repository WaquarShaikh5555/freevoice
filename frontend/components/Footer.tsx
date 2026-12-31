export function Footer() {
  return (
    <footer className="border-t border-line">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-2 px-4 py-6 text-xs text-muted sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-10">
        <span>Made By Waquar, An Eternalz Project</span>
        <a
          href="https://eternalz.me/"
          target="_blank"
          rel="noreferrer"
          className="w-fit transition hover:text-white hover:underline hover:underline-offset-4"
        >
          Read more about me on eternalz.me
        </a>
      </div>
    </footer>
  );
}
