import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

function BootstrapPlaceholder() {
  return <main>Neuro Code Desktop</main>;
}

const rootElement = document.getElementById('root');
if (rootElement) {
  createRoot(rootElement).render(
    <StrictMode>
      <BootstrapPlaceholder />
    </StrictMode>,
  );
}
