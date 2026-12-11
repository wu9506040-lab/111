import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { BRAND } from './brand';
import './styles/app.css';

document.title = `${BRAND.name} · ${BRAND.tagline}`;

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
