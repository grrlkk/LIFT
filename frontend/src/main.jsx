import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.jsx';
import './styles.css';
class Boundary extends React.Component {
  state = { error: false };
  static getDerivedStateFromError() { return { error: true }; }
  render() {
    return this.state.error ? <div className="fatal-error"><h1>화면을 불러오지 못했습니다.</h1><p>저장된 실행은 유지됩니다.</p><button onClick={() => location.reload()}>다시 열기</button></div> : this.props.children;
  }
}
createRoot(document.getElementById('root')).render(<Boundary><App/></Boundary>);
