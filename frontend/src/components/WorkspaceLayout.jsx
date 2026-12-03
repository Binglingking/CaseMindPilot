import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { useApp } from '../context/AppContext.jsx';
import DialogLayer from './DialogLayer.jsx';
import GlobalProgress from './GlobalProgress.jsx';

const MOBILE_QUERY = '(max-width: 900px)';

export default function WorkspaceLayout({ children, Sidebar, ProjectTopBar, edition }) {
  const { currentProject } = useApp();
  const { pathname } = useLocation();
  const [mobile, setMobile] = useState(() => window.matchMedia(MOBILE_QUERY).matches);
  const [menu, setMenu] = useState(false);
  const mainRef = useRef(null);
  const classic = edition === 'classic';

  useEffect(() => {
    const media = window.matchMedia(MOBILE_QUERY);
    const change = () => { setMobile(media.matches); if (!media.matches) setMenu(false); };
    media.addEventListener('change', change);
    return () => media.removeEventListener('change', change);
  }, []);

  useEffect(() => { mainRef.current?.scrollTo(0, 0); setMenu(false); }, [pathname]);

  return <div className={`app ${classic ? 'classic-app' : 'aurora-app'}`}>
    <a className="ui-skip-link" href="#workspace-main" onClick={event => { event.preventDefault(); mainRef.current?.focus(); }}>跳到主要内容</a>
    {!mobile && <Sidebar />}
    {mobile && menu && <DialogLayer label="工作区导航" className={classic ? 'classic-nav-drawer' : 'aurora-nav-drawer'} onDismiss={() => setMenu(false)}><Sidebar onDismiss={() => setMenu(false)} /></DialogLayer>}
    <main id="workspace-main" ref={mainRef} tabIndex={-1}>
      <ProjectTopBar mobile={mobile} menuOpen={menu} onMenu={() => setMenu(true)} />
      <div className="page-body" data-page={pathname.slice(1).replaceAll('/', '-')}>{children}</div>
    </main>
    {currentProject && <GlobalProgress project={currentProject} />}
  </div>;
}
