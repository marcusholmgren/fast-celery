"""
This module contains the Dramatiq worker and tasks for the booking service.
"""
import time
import anyio
import logging
import dramatiq
import os
from dramatiq.brokers.redis import RedisBroker
from dramatiq.brokers.stub import StubBroker
from dramatiq.results import Results
from dramatiq.results.backends import RedisBackend, StubBackend
from dramatiq.middleware import AsyncIO, Retries
from sqlalchemy import select
from .db import db
from .models import Booking

# Configure logging
logger = logging.getLogger(__name__)

# Configure Broker and Result Backend
if os.getenv("UNIT_TESTS") == "1":
    result_backend = StubBackend()
    broker = StubBroker()
    broker.add_middleware(Results(backend=result_backend))
    broker.add_middleware(AsyncIO())
    dramatiq.set_broker(broker)
else:
    # Configure Redis Broker and Result Backend
    redis_broker = RedisBroker(host="redis", port=6379)
    result_backend = RedisBackend(host="redis", port=6379)
    redis_broker.add_middleware(Results(backend=result_backend))
    redis_broker.add_middleware(AsyncIO())
    dramatiq.set_broker(redis_broker)


class PaymentFailed(Exception):
    """Custom exception for payment failures."""
    pass


async def _process_payment(booking_id):
    """
    Helper function to process the payment for a booking.

    Args:
        booking_id (int): The ID of the booking to process the payment for.
    """
    async with db.Session() as session:
        booking = await session.get(Booking, booking_id)
        if not booking:
            logger.error(f"Booking with id {booking_id} not found for payment processing.")
            return

        logger.info(f"Processing payment for booking_id: {booking_id}")
        time.sleep(2)

        # Simulate a payment failure for even booking ids
        if booking_id % 2 == 0:
            booking.status = "payment_failed"
            await session.commit()
            logger.warning(f"Payment failed for booking_id: {booking_id}. Triggering compensation.")
            raise PaymentFailed(f"Card declined for booking {booking_id}")

        booking.status = "payment_processed"
        await session.commit()
        logger.info(f"Payment processed successfully for booking_id: {booking_id}")


@dramatiq.actor(max_retries=5)
async def process_payment(booking_id):
    """
    Dramatiq actor to process the payment for a booking.

    Args:
        booking_id (int): The ID of the booking to process the payment for.
    """
    logger.info(f"Starting payment processing for booking_id: {booking_id}")
    await _process_payment(booking_id)
    return booking_id


async def _send_confirmation_email(booking_id):
    """
    Helper function to send a confirmation email for a booking.

    Args:
        booking_id (int): The ID of the booking to send the confirmation email for.
    """
    async with db.Session() as session:
        booking = await session.get(Booking, booking_id)
        if not booking:
            logger.error(f"Booking with id {booking_id} not found for sending confirmation.")
            return
        logger.info(f"Sending confirmation email for booking_id: {booking_id}")
        time.sleep(2)
        booking.status = "confirmed"
        await session.commit()
        logger.info(f"Booking {booking_id} confirmed and email sent.")


@dramatiq.actor
async def send_confirmation_email(booking_id):
    """
    Dramatiq actor to send a confirmation email for a booking.

    Args:
        booking_id (int): The ID of the booking to send the confirmation email for.
    """
    logger.info(f"Sending confirmation email for booking_id: {booking_id}")
    await _send_confirmation_email(booking_id)
    return booking_id


async def _cancel_booking(booking_id):
    """
    Helper function to cancel a booking.

    Args:
        booking_id (int): The ID of the booking to cancel.
    """
    async with db.Session() as session:
        booking = await session.get(Booking, booking_id)
        if not booking:
            logger.error(f"Booking with id {booking_id} not found for cancellation.")
            return
        booking.status = "cancelled"
        await session.commit()
        logger.warning(f"Booking {booking_id} has been cancelled due to a failure in the saga.")


@dramatiq.actor
async def cancel_booking(message_data, exception_data):
    """
    Dramatiq actor to cancel a booking. This is used as an error handler in the booking saga.

    Args:
        message_data (dict): The message data of the failed task.
        exception_data (dict): The exception data.
    """
    booking_id = message_data['args'][0]
    logger.info(f"Cancelling booking_id: {booking_id} due to failed task.")
    await _cancel_booking(booking_id)


@dramatiq.actor
def booking_saga(booking_id):
    """
    Dramatiq actor that orchestrates the booking saga.
    The saga is a pipeline of tasks that are executed in order.
    If any task in the pipeline fails, the `cancel_booking` actor is called.

    Args:
        booking_id (int): The ID of the booking to start the saga for.
    """
    # Create a pipeline of tasks for the saga.
    # The pipeline consists of processing the payment and sending a confirmation email.
    # If any of these tasks fail, the `on_failure` handler is called, which cancels the booking.

    # We use message_with_options to attach the on_failure callback to each step of the pipeline
    # that we want to trigger the compensation logic.

    # Note: In Dramatiq pipelines, the result of the previous actor is passed as the LAST argument
    # to the next actor. process_payment returns booking_id, so send_confirmation_email will receive
    # booking_id as argument.

    payment_message = process_payment.message_with_options(
        args=(booking_id,),
        on_failure=cancel_booking
    )

    email_message = send_confirmation_email.message_with_options(
        on_failure=cancel_booking
    )

    pipeline = (payment_message | email_message)
    pipeline.run()


async def _get_unprocessed_bookings():
    """
    Helper function to get all unprocessed bookings from the database.
    """
    async with db.Session() as session:
        unprocessed = await session.execute(
            select(Booking).where(Booking.status == "pending")
        )
        return unprocessed.scalars().all()


@dramatiq.actor(store_results=True)
async def get_unprocessed_bookings():
    """
    Dramatiq actor to get all unprocessed bookings and return their IDs.
    """
    logger.info("Checking for unprocessed bookings.")
    unprocessed_bookings = await _get_unprocessed_bookings()
    booking_ids = [b.id for b in unprocessed_bookings]
    logger.info(f"Found {len(booking_ids)} unprocessed bookings: {booking_ids}")
    return booking_ids
