import { LoaderCircle } from 'lucide-react';

export default function LoadingSpinner({ message = '正在加载…' }) {
  return <div className="ui-state ui-loading" role="status"><LoaderCircle size={20} aria-hidden="true" />{message}</div>;
}
