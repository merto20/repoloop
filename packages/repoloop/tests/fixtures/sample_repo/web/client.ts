import { formatLabel } from "./utils";

export interface UserProfile {
  id: string;
  email: string;
}

export class UserClient {
  // Fetch a formatted user label
  fetchUser(profile: UserProfile): string {
    return formatLabel(profile.email);
  }
}

export function buildClient(): UserClient {
  return new UserClient();
}
