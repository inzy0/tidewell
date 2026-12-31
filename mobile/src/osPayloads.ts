/**
 * Payloads the phone pushes to Tier 1 (POST /api/ingest/{connection_id}, body {items: [...]}).
 * Shapes mirror the native APIs so the phone code is a thin serializer; Tier 1's
 * tier1/adapters/os_aggregator.py does all unit conversion and normalization.
 */

// ---------------------------------------------------------------- HealthKit (iOS)
export interface HKQuantityPayload {
  type: string; // e.g. "HKQuantityTypeIdentifierHeartRate"
  uuid: string; // HKSample.uuid, used for idempotent upserts
  start: string; // ISO-8601 with offset
  end?: string;
  tz?: string; // HKMetadataKeyTimeZone as offset, else device offset at sample time
  value: number;
  unit: string; // the HKUnit you read with: "count/min", "ms", "%", "mg/dL", "mmol/L", "kcal", "m", "kg", "degC"
  source?: { name?: string; bundleId?: string };
  device?: { model?: string; hardwareVersion?: string; localIdentifier?: string };
  metadata?: { HKWasUserEntered?: boolean };
}

/** One night: contiguous HKCategoryTypeIdentifierSleepAnalysis samples (gap < 1 h) grouped on the phone. */
export interface HKSleepNightPayload {
  type: "HKCategoryTypeIdentifierSleepAnalysis";
  uuid: string; // uuid of the first sample
  tz?: string;
  samples: { uuid: string; start: string; end: string; value: 0 | 1 | 2 | 3 | 4 | 5 }[]; // HKCategoryValueSleepAnalysis
  source?: { name?: string; bundleId?: string };
}

export interface HKWorkoutPayload {
  type: "HKWorkout";
  uuid: string;
  start: string;
  end: string;
  tz?: string;
  activityType: number; // HKWorkoutActivityType raw value
  duration?: number; // seconds
  totalEnergyBurned?: { value: number; unit: string };
  totalDistance?: { value: number; unit: string };
}

// ---------------------------------------------------------------- Health Connect (Android)
interface HCMetadata {
  id: string;
  dataOrigin?: { packageName: string };
  device?: { type?: number; manufacturer?: string; model?: string }; // Device.TYPE_*
  recordingMethod?: 0 | 1 | 2 | 3; // Metadata.RECORDING_METHOD_*
}

export type HCRecordPayload =
  | { recordType: "HeartRateRecord"; startTime: string; endTime: string; startZoneOffset?: string;
      samples: { time: string; beatsPerMinute: number }[]; metadata: HCMetadata }
  | { recordType: "RestingHeartRateRecord"; time: string; zoneOffset?: string; beatsPerMinute: number; metadata: HCMetadata }
  | { recordType: "HeartRateVariabilityRmssdRecord"; time: string; zoneOffset?: string; heartRateVariabilityMillis: number; metadata: HCMetadata }
  | { recordType: "OxygenSaturationRecord"; time: string; zoneOffset?: string; percentage: number; metadata: HCMetadata }
  | { recordType: "BloodGlucoseRecord"; time: string; zoneOffset?: string; level: { inMillimolesPerLiter: number }; metadata: HCMetadata }
  | { recordType: "BloodPressureRecord"; time: string; zoneOffset?: string; systolic: { inMillimetersOfMercury: number };
      diastolic: { inMillimetersOfMercury: number }; metadata: HCMetadata }
  | { recordType: "RespiratoryRateRecord"; time: string; zoneOffset?: string; rate: number; metadata: HCMetadata }
  | { recordType: "BodyTemperatureRecord"; time: string; zoneOffset?: string; temperature: { inCelsius: number }; metadata: HCMetadata }
  | { recordType: "WeightRecord"; time: string; zoneOffset?: string; weight: { inKilograms: number }; metadata: HCMetadata }
  | { recordType: "StepsRecord"; startTime: string; endTime: string; startZoneOffset?: string; count: number; metadata: HCMetadata }
  | { recordType: "ActiveCaloriesBurnedRecord"; startTime: string; endTime: string; startZoneOffset?: string;
      energy: { inKilocalories: number }; metadata: HCMetadata }
  | { recordType: "DistanceRecord"; startTime: string; endTime: string; startZoneOffset?: string; distance: { inMeters: number }; metadata: HCMetadata }
  | { recordType: "SleepSessionRecord"; startTime: string; endTime: string; startZoneOffset?: string; title?: string;
      stages: { startTime: string; endTime: string; stage: number }[]; metadata: HCMetadata } // SleepSessionRecord.STAGE_TYPE_*
  | { recordType: "ExerciseSessionRecord"; startTime: string; endTime: string; startZoneOffset?: string;
      exerciseType: number; title?: string; metadata: HCMetadata };

/** POST /api/connections/{id}/health-connect-permissions after every getGrantedPermissions() call. */
export interface HCPermissionReport {
  granted_permissions: string[]; // e.g. "android.permission.health.READ_HEART_RATE"
  first_granted_at?: string; // when the user first granted access: the 30-day history window is anchored here
}

/** Health Connect: without READ_HEALTH_DATA_HISTORY only data from 30 days before the first grant is readable. */
export const HC_HISTORY_PERMISSION = "android.permission.health.READ_HEALTH_DATA_HISTORY";
export const HC_BACKGROUND_PERMISSION = "android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND";
export const HC_DEFAULT_WINDOW_DAYS = 30;

export type OSPayload = HKQuantityPayload | HKSleepNightPayload | HKWorkoutPayload | HCRecordPayload;
