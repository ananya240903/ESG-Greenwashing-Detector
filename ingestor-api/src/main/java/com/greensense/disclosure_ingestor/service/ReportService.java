package com.greensense.disclosure_ingestor.service;

import com.greensense.disclosure_ingestor.messaging.ReportJobPublisher;
import com.greensense.disclosure_ingestor.model.Report;
import com.greensense.disclosure_ingestor.model.ReportStatus;
import com.greensense.disclosure_ingestor.repository.ReportRepository;
import com.greensense.disclosure_ingestor.storage.ReportStorage;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.UncheckedIOException;
import java.util.EnumSet;
import java.util.List;
import java.util.NoSuchElementException;
import java.util.Optional;
import java.util.Set;

@Service
public class ReportService {

    private static final Logger log = LoggerFactory.getLogger(ReportService.class);

    private final ReportRepository repository;
    private final ReportStorage storage;
    private final ReportJobPublisher publisher;

    public ReportService(ReportRepository repository, ReportStorage storage, ReportJobPublisher publisher) {
        this.repository = repository;
        this.storage = storage;
        this.publisher = publisher;
    }

    /** created = false means the same PDF was uploaded before; the existing report is returned. */
    public record UploadResult(Report report, boolean created) {
    }

    /**
     * Stores the PDF, records it, then queues it. The row is committed before the Kafka
     * message is sent, so the parser worker always finds the report it is told about.
     * If sending fails, the report stays UPLOADED and can be re-queued with reprocess().
     */
    public UploadResult upload(MultipartFile file, String company, int fiscalYear) {
        ReportStorage.StoredFile stored = storage.store(file);

        Optional<Report> existing = repository.findBySha256(stored.sha256());
        if (existing.isPresent()) {
            storage.delete(stored.key());
            return new UploadResult(existing.get(), false);
        }

        Report report = new Report();
        report.setCompany(company.strip());
        report.setFiscalYear(fiscalYear);
        report.setOriginalFilename(Optional.ofNullable(file.getOriginalFilename()).orElse("report.pdf"));
        report.setStorageKey(stored.key());
        report.setSha256(stored.sha256());
        report = repository.save(report);

        publisher.publishUploaded(report.getId());
        return new UploadResult(report, true);
    }

    /** Puts a report back at the start of the pipeline, e.g. after a parser fix or a failure. */
    public Report reprocess(long id) {
        Report report = get(id);
        report.setStatus(ReportStatus.UPLOADED);
        report.setError(null);
        report = repository.save(report);
        log.info("Re-queued report {} ({} FY{})", id, report.getCompany(), report.getFiscalYear());
        publisher.publishUploaded(report.getId());
        return report;
    }

    /** A worker is parsing or analysing the report right now, so it cannot be removed yet. */
    public static class ReportBusyException extends RuntimeException {
        public ReportBusyException(String message) {
            super(message);
        }
    }

    private static final Set<ReportStatus> BUSY = EnumSet.of(ReportStatus.PARSING, ReportStatus.ANALYZING);

    /**
     * Removes a report, everything derived from it, and its PDF. Refused while a worker is on it.
     * A report still queued (UPLOADED or PARSED) can go: the workers skip IDs that no longer exist.
     */
    public void delete(long id) {
        Report report = get(id);
        if (repository.deleteUnlessIn(id, BUSY) == 0) {
            throw new ReportBusyException("Report " + id + " is being processed (" + get(id).getStatus()
                    + "); try again when it has finished");
        }
        log.info("Removed report {} ({} FY{}, {})", id, report.getCompany(), report.getFiscalYear(),
                report.getOriginalFilename());
        try {
            storage.delete(report.getStorageKey());
        } catch (UncheckedIOException e) {
            // The report is gone either way; an orphaned file is harmless and only costs disk.
            log.warn("Removed report {} but could not delete its file {}", id, report.getStorageKey(), e);
        }
    }

    public Report get(long id) {
        return repository.findById(id).orElseThrow(() -> new NoSuchElementException("No report " + id));
    }

    public List<Report> list(String company) {
        return company == null || company.isBlank()
                ? repository.findAllByOrderByCreatedAtDesc()
                : repository.findByCompanyContainingIgnoreCaseOrderByFiscalYearDesc(company.strip());
    }
}
