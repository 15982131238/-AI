import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './index.css';

const container = document.getElementById('root');
if (container === null) {
  throw new Error('未找到页面挂载点');
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
