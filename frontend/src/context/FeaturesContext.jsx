import { createContext, useContext, useEffect, useState } from 'react'
import { featureService } from '../services'

// null while loading. A server without this endpoint has none of the optional features.
const FeaturesContext = createContext(null)

export function FeaturesProvider({ children }) {
  const [features, setFeatures] = useState(null)

  useEffect(() => {
    let active = true
    featureService.get()
      .then(({ data }) => active && setFeatures(data))
      .catch((error) => active && setFeatures({ investigations: false, radar: false, unreachable: !error.response }))
    return () => { active = false }
  }, [])

  return <FeaturesContext.Provider value={features}>{children}</FeaturesContext.Provider>
}

export const useFeatures = () => useContext(FeaturesContext)
