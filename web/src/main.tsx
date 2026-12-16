import '@fontsource-variable/inter';
import 'maplibre-gl/dist/maplibre-gl.css';
import './styles.css';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { App } from './App';

createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <Routes>
      <Route element={<App />}>
        <Route path="explorer" />
        <Route path="viability" />
        <Route path="*" element={<Navigate to="/viability" replace />} />
      </Route>
    </Routes>
  </BrowserRouter>,
);
