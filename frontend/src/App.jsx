import React, { useState, useEffect } from 'react';
import { Routes, Route, NavLink, Link, useLocation } from 'react-router-dom';
import './App.css';
import { checkConnection } from './api';
import Dashboard from './pages/Dashboard';
import Duplicates from './pages/Duplicates';
import Similar from './pages/Similar';
import Files from './pages/Files';
import Settings from './pages/Settings';
import Recovery from './pages/Recovery';
import NotFound from './pages/NotFound';

function App() {
  const location = useLocation();
  const [connection, setConnection] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    loadConnection();
  }, []);

  const loadConnection = async () => {
    try {
      const data = await checkConnection();
      setConnection(data);
    } catch (error) {
      console.error('Failed to check connection:', error);
      setConnection({ connected: false, error: 'Failed to connect' });
    } finally {
      setLoading(false);
    }
  };

  const local = connection?.account_id === 'local';

  if (loading) {
    return (
      <div className="loading-screen">
        <div className="spinner"></div>
        <p>Connecting to storage...</p>
      </div>
    );
  }

  if (!connection?.connected && location.pathname !== '/settings') {
    return (
      <div className="error-screen">
        <h1>Connection Error</h1>
        <p>Unable to connect to storage. Check the backend configuration.</p>
        {connection?.error && <p className="text-secondary">{connection.error}</p>}
        <Link to="/settings">
          <button className="btn-primary">Go to Settings</button>
        </Link>
      </div>
    );
  }

  return (
      <div className="app">
        <nav className="sidebar">
          <div className="sidebar-header">
            <h2>dbxclean</h2>
            <p className="text-small text-secondary">{local ? 'Local storage' : connection.name}</p>
          </div>

          <div className="sidebar-nav">
            <NavLink to="/" className={({ isActive }) => isActive ? "nav-item active" : "nav-item"} end>
              <span className="nav-icon">📊</span>
              Dashboard
            </NavLink>
            <NavLink to="/duplicates" className={({ isActive }) => isActive ? "nav-item active" : "nav-item"}>
              <span className="nav-icon">📋</span>
              Duplicates
            </NavLink>
            <NavLink to="/similar" className={({ isActive }) => isActive ? "nav-item active" : "nav-item"}>
              <span className="nav-icon">🖼️</span>
              Similar Images
            </NavLink>
            <NavLink to="/files" className={({ isActive }) => isActive ? "nav-item active" : "nav-item"}>
              <span className="nav-icon">📁</span>
              All Files
            </NavLink>
            <NavLink to="/recovery" className={({ isActive }) => isActive ? "nav-item active" : "nav-item"}>
              <span className="nav-icon">↩</span>
              Recovery
            </NavLink>
            <NavLink to="/settings" className={({ isActive }) => isActive ? "nav-item active" : "nav-item"}>
              <span className="nav-icon">⚙️</span>
              Settings
            </NavLink>
          </div>

          <div className="sidebar-footer">
            <p className="text-tiny text-secondary">
              dbxclean
            </p>
          </div>
        </nav>

        <main className="main-content">
          <Routes>
            <Route path="/" element={<Dashboard connection={connection} />} />
            <Route path="/duplicates" element={<Duplicates local={local} />} />
            <Route path="/similar" element={<Similar local={local} />} />
            <Route path="/files" element={<Files />} />
            <Route path="/recovery" element={<Recovery local={local} />} />
            <Route path="/settings" element={<Settings connection={connection} />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </main>
      </div>
  );
}

export default App;
