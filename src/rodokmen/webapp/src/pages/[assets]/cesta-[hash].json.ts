import { journeyHash, journeyJson } from '../../lib/journey-data.ts';

export const getStaticPaths = () => [{ params: { assets: '_astro', hash: journeyHash } }];

export const GET = () => new Response(journeyJson, { headers: { 'Content-Type': 'application/json; charset=utf-8' } });
