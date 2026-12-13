import { toolNames, type Drawing } from '../drawing/DrawingModel';
import { worldAssetFor } from '../market-data/worldAssets';
import { formatPrice } from './format';

export function drawingLabel(drawings: readonly Drawing[], drawing: Drawing) {
  return `${toolNames[drawing.type]} ${drawings.indexOf(drawing) + 1}`;
}

export function drawingPrice(symbol: string, price?: number | null) {
  return formatPrice(price, worldAssetFor(symbol)?.precision);
}
