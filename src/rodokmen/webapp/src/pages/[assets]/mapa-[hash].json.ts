import { mapHash, mapJson } from '../../lib/map-data.ts';

export const getStaticPaths = () => [{ params: { assets: '_astro', hash: mapHash } }];

export const GET = () => new Response(mapJson, { headers: { 'Content-Type': 'application/json; charset=utf-8' } });
