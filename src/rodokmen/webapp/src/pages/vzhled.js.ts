import { themeScript } from '../lib/theme.ts';

export const GET = () => new Response(themeScript, { headers: { 'Content-Type': 'text/javascript; charset=utf-8' } });
