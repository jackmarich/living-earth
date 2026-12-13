/**
 * Data attribution, always visible. Text is exactly as in docs/data-sources.md:
 *   "Flight data: [adsb.fi](https://adsb.fi)" and
 *   "Earthquake data courtesy of the U.S. Geological Survey."
 * The basemap (OpenFreeMap / OpenMapTiles / OSM) credit is MapLibre's own
 * attribution control, kept expanded in the opposite corner.
 */
export function Attribution() {
  return (
    <footer className="attrib">
      <span>
        Flight data:{' '}
        <a href="https://adsb.fi" target="_blank" rel="noreferrer">
          adsb.fi
        </a>
      </span>
      <span className="attrib-sep" aria-hidden="true" />
      <span>Earthquake data courtesy of the U.S. Geological Survey.</span>
    </footer>
  )
}
