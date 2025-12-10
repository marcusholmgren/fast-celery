
import pytest
import dramatiq
import os
from unittest.mock import MagicMock, patch, AsyncMock
from dramatiq.brokers.stub import StubBroker
from dramatiq.results import Results
from dramatiq.results.backends import StubBackend

# Ensure UNIT_TESTS is set before importing app.worker
os.environ["UNIT_TESTS"] = "1"

from app.worker import process_payment, send_confirmation_email, booking_saga, get_unprocessed_bookings
import app.worker

# Get the broker configured in app.worker
broker = dramatiq.get_broker()

@pytest.fixture
def stub_broker():
    broker.flush_all()
    return broker


@pytest.fixture
def stub_worker():
    worker = dramatiq.Worker(broker, worker_timeout=100)
    worker.start()
    yield worker
    worker.stop()


@patch("app.worker._process_payment", new_callable=AsyncMock)
def test_process_payment(mock_process, stub_broker, stub_worker):
    process_payment.send(1)

    # Wait for processing
    stub_broker.join(process_payment.queue_name)
    stub_worker.join()

    mock_process.assert_called_with(1)


@patch("app.worker._process_payment", new_callable=AsyncMock)
@patch("app.worker._send_confirmation_email", new_callable=AsyncMock)
def test_saga_chain(mock_email, mock_process, stub_broker, stub_worker):
    # Test if the saga actor sends messages to the pipeline.
    booking_saga.send(1)

    # Wait for everything
    # booking_saga is in default queue (or whatever queue it is assigned to)
    stub_broker.join(booking_saga.queue_name)

    # booking_saga enqueues pipeline messages.
    # process_payment is next.
    stub_broker.join(process_payment.queue_name)

    # send_confirmation_email is next.
    stub_broker.join(send_confirmation_email.queue_name)

    stub_worker.join()

    mock_process.assert_called_with(1)
    # The result of process_payment is passed to send_confirmation_email?
    # In app/worker.py:
    # pipeline = (payment_message | email_message)
    # process_payment returns booking_id.
    # So send_confirmation_email receives booking_id.
    mock_email.assert_called_with(1)
