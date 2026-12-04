import { render, screen } from '@testing-library/react';
import App from './App';
import { LanguageProvider } from './LanguageContext';

test('renders minimalist ledger home shell and research button', () => {
    render(
        <LanguageProvider>
            <App />
        </LanguageProvider>
    );
    expect(screen.getByRole('button', { name: /返回首页总览|Return to home overview/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /历史回测与研究|Backtest & Research/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /开始设置长期目标|Set up my long-term goal/ })).toBeInTheDocument();
});
