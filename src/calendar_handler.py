"""Google Calendar API handler for managing calendar events and alerts."""

import logging
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from src.config import TIMEZONE

logger = logging.getLogger(__name__)


class CalendarHandler:
    """Handle Google Calendar API operations."""
    
    def __init__(self, credentials):
        """Initialize Calendar handler with credentials.
        
        Args:
            credentials: Google API credentials
        """
        self.service = build('calendar', 'v3', credentials=credentials, cache_discovery=False)
        self.credentials = credentials
    
    def create_event(self, title: str, start_time: str, end_time: Optional[str] = None, 
                    description: str = "", attendees: Optional[List[str]] = None,
                    reminder_minutes: int = 10, calendar_id: str = 'primary') -> Optional[str]:
        """Create a calendar event.
        
        Args:
            title: Event title
            start_time: Event start time (ISO format: 2026-05-27T10:00:00)
            end_time: Event end time (ISO format)
            description: Event description
            attendees: List of attendee email addresses
            reminder_minutes: Minutes before event to set reminder
            calendar_id: Calendar ID (default: primary)
            
        Returns:
            Event ID if successful, None otherwise
        """
        try:
            if not end_time:
                # Default 1 hour duration
                start_dt = datetime.fromisoformat(start_time.replace('Z', '+00:00'))
                end_dt = start_dt + timedelta(hours=1)
                end_time = end_dt.isoformat()

            # Calendar API requires timezone — handled via timeZone field in event body
            event = {
                'summary': title,
                'description': description,
                'start': {
                    'dateTime': start_time,
                    'timeZone': TIMEZONE,
                },
                'end': {
                    'dateTime': end_time,
                    'timeZone': TIMEZONE,
                },
                'reminders': {
                    'useDefault': False,
                    'overrides': [
                        {
                            'method': 'popup',
                            'minutes': reminder_minutes
                        }
                    ]
                }
            }
            
            if attendees:
                event['attendees'] = [{'email': email} for email in attendees]
            
            created_event = self.service.events().insert(
                calendarId=calendar_id,
                body=event
            ).execute()
            
            event_id = created_event.get('id')
            logger.info(f"Event '{title}' created with ID: {event_id}")
            return event_id
            
        except HttpError as error:
            logger.error(f"An error occurred creating event: {error}")
            return None
        except ValueError as error:
            logger.error(f"Invalid datetime format: {error}")
            return None
    
    def update_event(self, event_id: str, title: Optional[str] = None, 
                    start_time: Optional[str] = None, end_time: Optional[str] = None,
                    calendar_id: str = 'primary') -> bool:
        """Update an existing calendar event.
        
        Args:
            event_id: Event ID to update
            title: New event title
            start_time: New start time
            end_time: New end time
            calendar_id: Calendar ID
            
        Returns:
            True if successful, False otherwise
        """
        try:
            event = self.service.events().get(
                calendarId=calendar_id,
                eventId=event_id
            ).execute()
            
            if title:
                event['summary'] = title
            if start_time:
                event['start']['dateTime'] = start_time
            if end_time:
                event['end']['dateTime'] = end_time
            
            self.service.events().update(
                calendarId=calendar_id,
                eventId=event_id,
                body=event
            ).execute()
            
            logger.info(f"Event {event_id} updated successfully")
            return True
            
        except HttpError as error:
            logger.error(f"An error occurred updating event: {error}")
            return False
    
    def delete_event(self, event_id: str, calendar_id: str = 'primary') -> bool:
        """Delete a calendar event.
        
        Args:
            event_id: Event ID to delete
            calendar_id: Calendar ID
            
        Returns:
            True if successful, False otherwise
        """
        try:
            self.service.events().delete(
                calendarId=calendar_id,
                eventId=event_id
            ).execute()
            
            logger.info(f"Event {event_id} deleted successfully")
            return True
            
        except HttpError as error:
            logger.error(f"An error occurred deleting event: {error}")
            return False
    
    def list_events(self, time_min: Optional[str] = None, time_max: Optional[str] = None,
                   max_results: int = 10, calendar_id: str = 'primary') -> List[Dict[str, Any]]:
        """List calendar events.
        
        Args:
            time_min: Minimum start time (ISO format)
            time_max: Maximum start time (ISO format)
            max_results: Maximum number of events
            calendar_id: Calendar ID
            
        Returns:
            List of event dictionaries
        """
        try:
            if not time_min:
                # Default to now
                time_min = datetime.utcnow().isoformat() + 'Z'
            
            results = self.service.events().list(
                calendarId=calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                maxResults=max_results,
                singleEvents=True,
                orderBy='startTime'
            ).execute()
            
            events = results.get('items', [])
            logger.info(f"Listed {len(events)} events")
            return events
            
        except HttpError as error:
            logger.error(f"An error occurred listing events: {error}")
            return []
