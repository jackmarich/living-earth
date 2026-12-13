/**
 * Data attribution, always visible. Text is exactly as in docs/data-sources.md:
 *   "Flight data: [adsb.fi](https://adsb.fi)",
 *   "Ship data: [Open Waters AIS](https://openwaters.io/ais/)",
 *   "Fire data: [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov)",
 *   "Storm data: [GDACS](https://www.gdacs.org)" and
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
      <span>
        Ship data:{' '}
        <a href="https://openwaters.io/ais/" target="_blank" rel="noreferrer">
          Open Waters AIS
        </a>
      </span>
      <span className="attrib-sep" aria-hidden="true" />
      <span>
        Fire data:{' '}
        <a href="https://firms.modaps.eosdis.nasa.gov" target="_blank" rel="noreferrer">
          NASA FIRMS
        </a>
      </span>
      <span className="attrib-sep" aria-hidden="true" />
      <span>
        Storm data:{' '}
        <a href="https://www.gdacs.org" target="_blank" rel="noreferrer">
          GDACS
        </a>
      </span>
      <span className="attrib-sep" aria-hidden="true" />
      <span>Earthquake data courtesy of the U.S. Geological Survey.</span>
    </footer>
  )
}
